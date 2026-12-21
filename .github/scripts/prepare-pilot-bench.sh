#!/usr/bin/env bash
set -euo pipefail

mode="${1:?mode required (be or e2e)}"
export PATH="$HOME/pilot/bin:$HOME/.local/bin:$PATH"
printf '%s\n' "$HOME/pilot/bin" "$HOME/.local/bin" >> "$GITHUB_PATH"
bench_dir="$HOME/pilot/benches/frappe-bench"

update_repo() {
	local dir="$1" remote="$2" ref="$3"
	git -C "$dir" fetch --no-tags --depth 1 "$remote" "$ref" >/dev/null 2>&1
	git -C "$dir" checkout -f FETCH_HEAD >/dev/null 2>&1
}

# //// Neoffice — Frappe 16 pins its own litellm (1.103.2) and our Builder pins the fleet's (1.100.4, on Frappe 15): one
# //// environment cannot hold both and Pilot refuses the Builder. On this bench only, Frappe's pin wins (a uv override).
# //// The Builder's pin has to move before the fleet goes to Frappe 16; remove this then.
override_frappe_pins() {
	local file="${RUNNER_TEMP:-/tmp}/uv-overrides.txt"
	sed -n 's/^[[:space:]]*"\(litellm==[^"]*\)",.*/\1/p' "$bench_dir/apps/frappe/pyproject.toml" > "$file"
	export UV_OVERRIDE="$file"
}

if [[ "${BENCH_HIT:-}" == "true" && -x "$bench_dir/env/bin/python" && -d "$bench_dir/apps/commera" ]]; then
	echo "::notice::Pilot bench exact cache HIT (${mode}) — updating commera in place"
	cd "$bench_dir"
	update_repo apps/commera "$GITHUB_WORKSPACE" HEAD
	git -C apps/commera clean -fdx >/dev/null
elif [[ -x "$bench_dir/env/bin/python" && -d "$bench_dir/apps/commera" && -d "$bench_dir/apps/frappe" ]]; then
	echo "::notice::Pilot bench prefix cache HIT (${mode}) — fast-updating apps in place"
	cd "$bench_dir"
	old_pyproj="$(sha256sum apps/commera/pyproject.toml 2>/dev/null | awk '{print $1}' || true)"
	# //// Neoffice — Builder's own dependencies can change with our fork's branch: reinstall it when its pyproject moved.
	old_builder_pyproj="$(sha256sum apps/builder/pyproject.toml 2>/dev/null | awk '{print $1}' || true)"
	# //// Neoffice — Frappe and ERPNext are pinned to version-16, the next line our fleet runs after 15; upstream follows
	# //// develop (17), which none of our instances runs. See the note at `pilot new` below.
	update_repo apps/frappe origin version-16 &
	p1=$!
	update_repo apps/erpnext origin version-16 &
	p2=$!
	# //// Neoffice — our Builder fork, see the note at `pilot get-app` below.
	update_repo apps/builder https://github.com/bvisible/builder.git version-15 &
	p3=$!
	update_repo apps/commera "$GITHUB_WORKSPACE" HEAD &
	p4=$!
	wait "$p1" "$p2" "$p3" "$p4"
	override_frappe_pins # //// Neoffice — see above
	git -C apps/commera clean -fdx >/dev/null
	new_pyproj="$(sha256sum apps/commera/pyproject.toml | awk '{print $1}')"
	# //// Neoffice — see old_builder_pyproj above.
	new_builder_pyproj="$(sha256sum apps/builder/pyproject.toml | awk '{print $1}')"
	if [[ "$old_builder_pyproj" != "$new_builder_pyproj" ]]; then
		command -v uv >/dev/null || python -m pip install --quiet uv
		uv pip install --quiet --python env/bin/python -e apps/builder
	fi
	if [[ "$old_pyproj" != "$new_pyproj" ]]; then
		# uv comes from Pilot's installer, which the cached bench skips
		command -v uv >/dev/null || python -m pip install --quiet uv
		uv pip install --quiet --python env/bin/python -e apps/commera
	fi
else
	echo "::notice::Pilot bench cache MISS (${mode}) — initializing Pilot bench"
	# A restored cache that failed the checks above still holds ~/pilot/.admin-venv, which stops the installer.
	[[ "${GITHUB_ACTIONS:-}" == "true" ]] && rm -rf "$HOME/pilot"
	echo 'man-db man-db/auto-update boolean false' | sudo debconf-set-selections
	curl -fsSL https://raw.githubusercontent.com/frappe/pilot/develop/install.sh | sh -s -- --ci
	# //// Neoffice — upstream builds this bench on Frappe develop (17), where ERPNext no longer has Payment Gateway Account
	# //// and where nothing of ours runs. The fork's bench is Frappe 16; the `Tests` workflow covers 15 and 16. Move it up
	# //// when the fleet prepares 17.
	pilot new frappe-bench --frappe-branch version-16 --database mariadb
	pilot -b frappe-bench set-bench-config admin_allow_site_to_pilot_communication false
	pilot -b frappe-bench set-bench-config mariadb_existing true
	pilot -b frappe-bench set-bench-config mariadb_host 127.0.0.1
	pilot -b frappe-bench set-bench-config mariadb_port 3306
	pilot -b frappe-bench set-bench-config mariadb_admin_user root
	pilot -b frappe-bench set-bench-config mariadb_password root
	pilot -b frappe-bench set-bench-config watch_apps_js false
	pilot -b frappe-bench set-bench-config reload_python false

	if [[ "$mode" == "be" ]]; then
		pilot -b frappe-bench init --skip-frontend
	else
		pilot -b frappe-bench init
	fi

	cd "$bench_dir"
	override_frappe_pins # //// Neoffice — see above
	git -C "$GITHUB_WORKSPACE" branch -f ci-head HEAD
	# //// Neoffice — ERPNext follows the same line as Frappe, above.
	CI=Yes pilot get-app https://github.com/frappe/erpnext.git --branch version-16 --skip-assets
	CI=Yes pilot get-app "$GITHUB_WORKSPACE" --branch ci-head --skip-assets
	# //// Neoffice — the bench carries OUR Builder (bvisible/builder, version-15), not frappe/builder develop: the fork's shop menus link to the
	# //// Neoffice — Builder fork's `Site Menu` doctype (3401c4ad, 17.12.2026), which upstream Builder does not have, so `bench migrate` died on the menu
	# //// Neoffice — patches ("DocType Site Menu not found") and the CI and E2E workflows were red. Remove when upstream Builder has `Site Menu`.
	CI=Yes pilot get-app https://github.com/bvisible/builder.git --branch version-15 --skip-assets

	if [[ "$mode" == "be" ]]; then
		uv pip install --quiet --python env/bin/python -e "apps/frappe[test]"
	fi
fi

cd "$bench_dir"

# Keep common_site_config free of db_socket so `pilot new-site` connects via 127.0.0.1;
# setup-mariadb-sites.sh adds db_socket per site after provisioning.
if [[ "$mode" == "be" ]]; then
	jq 'del(.db_socket) + {redis_cache: "unix:///tmp/redis_cache.sock", redis_queue: "unix:///tmp/redis_queue.sock"}' \
		sites/common_site_config.json > "$RUNNER_TEMP/csc.json"
	mv "$RUNNER_TEMP/csc.json" sites/common_site_config.json
	for service in cache queue; do
		sock="/tmp/redis_${service}.sock"
		if ! redis-cli -s "$sock" ping 2>/dev/null | grep -qx PONG; then
			rm -f "$sock"
			setsid redis-server "config/redis_${service}.conf" --unixsocket "$sock" --unixsocketperm 777 </dev/null > "$RUNNER_TEMP/redis-${service}.log" 2>&1 &
			timeout 15 bash -c 'until redis-cli -s "$1" ping 2>/dev/null | grep -qx PONG; do sleep 0.1; done' _ "$sock"
		fi
	done
else
	jq 'del(.db_socket) + {webserver_port: 8010}' sites/common_site_config.json > "$RUNNER_TEMP/csc.json"
	mv "$RUNNER_TEMP/csc.json" sites/common_site_config.json
	for service in cache queue; do
		url="$(jq -r ".redis_${service}" sites/common_site_config.json)"
		if ! redis-cli -u "$url" ping 2>/dev/null | grep -qx PONG; then
			setsid redis-server "config/redis_${service}.conf" </dev/null > "$RUNNER_TEMP/redis-${service}.log" 2>&1 &
			timeout 15 bash -c 'until redis-cli -u "$1" ping 2>/dev/null | grep -qx PONG; do sleep 0.1; done' _ "$url"
		fi
	done
fi

rm -rf "$bench_dir/logs"/* "$bench_dir/sites/test_site"* "$bench_dir/sites/fresh_site"
