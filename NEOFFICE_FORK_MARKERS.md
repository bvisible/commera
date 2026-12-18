<!-- //// Neoffice — added file (no upstream equivalent) -->
# Neoffice fork markers — `bvisible/commera`

Every change we made to code we did not write carries a `//// Neoffice` comment saying
**why**. At the next upstream merge, `grep -rn "////"` gives the map of OUR intent versus theirs.

This file is the other half of that map: the divergences that **cannot carry a comment** (JSON,
lockfiles, build artifacts). The checker (`bvisible/neoffice-ci` → `scripts/fork_markers.py`) reads
it and treats a path named here as marked. It starts with the divergences of the commit-the-build
change (13.12.2026); the base commit and the other sections come with the fork-markers workflow.

### Base of the divergence

| | |
|---|---|
| our branch | `bvisible/commera` `version-15` |
| upstream | `bwhtech/commera`, branch `develop` |
| divergence base | `eb3528497560f9daa70627ea1f4bf7ab9b6c2ae7` (2026-12-18, tip of `bwhtech/commera` `develop` when it was merged whole), contained in our branch |
| upstream not yet merged | 0 commits at the merge of 2026-12-18 (448 commits, 141 conflicts); the upstream is merged whole, never picked. The method and the traps are in the vault: `Neoffice/Webshop/` note "La fusion de l'amont de Commera : la méthode" |

Upstream asks Frappe 16; `version-15` runs on Frappe 15 through the shims of `commera/frappe15.py`, each marked.

### Not-commentable divergences (JSON, lockfiles)

| Path | What diverges | At the merge |
|---|---|---|
| `package.json` | `scripts.build` no longer runs the build unconditionally: it prints `[skip-build]` and builds nothing when `commera/public/commera/assets` exists (unless `FORCE_REBUILD=1`), and upstream's command moved to `build:force`, which also installs the dashboard with `--frozen-lockfile`. `scripts.postinstall` regenerates `tailwind.css` only under `FORCE_REBUILD`. Reason: this branch **commits the built dashboard** (`.github/workflows/build-frontend.yml`), and a client instance (2 vCPU, 4 GB) runs out of memory on the build; `bench build --app commera` runs `yarn build` on every update. | Keep ours: re-apply the guard on top of whatever upstream's `build` becomes, keep `build:force`. The string `skip-build` is load-bearing: the update pipeline of the fleet reads it. |
| `dashboard/package-lock.json` | **Deleted.** `dashboard/yarn.lock` is the one lockfile of the dashboard: the fleet builds with yarn (`build:force` runs `yarn install --frozen-lockfile`), and two locks drift apart. | Upstream keeps both and edits this one with most dependency changes: a modify/delete conflict, resolved by deleting the file again. `scripts/check_repo_rules.py` skips its lockfile-sync check when one of the two is missing. |
| `babel_extractors.csv` | **Added file** (a CSV takes no comment). Maps the files that call the storefront's `t()` / `commera.t()` to `commera.localization.gettext_extractors.extract`, so `bench generate-pot-file --app commera` puts those strings in `commera/locale/main.pot` (Frappe's extractor reads `_()` and `__()` only). Also maps `commera/webshop_catalog/fields.py`, whose custom field labels no call marks. | Keep ours; upstream has no such file. |
| `commera/locale/{main.pot,fr.po,de.po,it.po,keep_empty.txt}` | **Added files** (PO and POT take no `////` marker). French, German and Italian as PO, never CSV (Neoffice rule). `keep_empty.txt` lists the texts left untranslated on purpose because another app of the fleet translates them (the check reads this list, never the apps of the bench). `commera/translations/ar.csv` stays the upstream's. | Keep ours; if upstream ships a language of these three as CSV, convert it into the PO (`bench migrate-csv-to-po`) and delete the CSV: Frappe reads a language's CSV before its PO. |
| `commera/translations/ar.csv` | Upstream's Arabic catalogue (a CSV takes no comment). The fork appends, at the end of the file, the Arabic of the strings it adds to the shop (price on request, delivery and returns, specifications, videos, backorder). | Keep the fork's rows. A row upstream adds for the same English text replaces ours. |
| `commera/{commera_ecommerce,discounts,shipping,shop_themes}/workspace/*/*.json` | **Added files** (JSON takes no comment). One Frappe 15 `Workspace` per module that ships a Frappe 16 sidebar, generated from the sidebar JSON by `commera/desk_workspaces.py` (`python3 commera/desk_workspaces.py`; `--check` fails when a file is stale), because Frappe 15 never reads `sidebar/`. `commera/tests/test_desk_workspaces.py` keeps both lists of links identical, and the sidebars stay untouched for Frappe 16. | Keep ours; upstream has no such files. When upstream changes a sidebar, regenerate and commit the four files. |
| `commera/discounts/doctype/commera_discount/`, `commera/discounts/doctype/commera_discount_code/` | **Deleted.** A shop discount is ERPNext's `Pricing Rule`, its codes are `Coupon Code` records, so the ERP's books, desk and till see the same ones (`commera/discounts/records.py` + `customizations.py`). The pricing engine of the old controller lives in `commera/discounts/shop_discount.py`. | Upstream edits these often: modify/delete conflict, resolved by deleting them again. Port a new field into `records.py` and `customizations.py`, an engine change into `shop_discount.py`. |
| `commera/discounts/doctype/commera_discount_use/commera_discount_use.json` | `discount` links to `Pricing Rule` and `code` is Data (upstream: links to its own two doctypes). `Commera Admin` reads it: it is the one doctype left in the module, and the desk opens the Discounts space only to an account that reads one. | Keep ours, and `modified` newer than upstream's. A sale billed straight at the desk is a use too: `sales_invoice` added, `sales_order` no longer required. |
| `commera/discounts/permissions.py` | **Added file.** `Commera Admin` holds `Pricing Rule` and `Coupon Code` for the shop's discounts only: the ERP's other rules and its gift cards stay out of its reach. |
| `commera/discounts/sidebar/discounts/discounts.json`, `commera/discounts/workspace/commera_discounts/commera_discounts.json` | The links open `Pricing Rule` and `Coupon Code` instead of upstream's doctypes. | Keep ours in the sidebar, then run `python3 commera/desk_workspaces.py`. |
| `commera/commera_ecommerce/doctype/commera_product_block/commera_product_block.json` | **Added file** (JSON takes no comment). The child table `Commera Product Block` (video, tab or offer of an item), the carrier of the webshop's videos, tabs and offers; read by `commera/webshop_catalog/content.py` only when its keys are on. | Keep ours; upstream has no such doctype. |
| `commera/commera_ecommerce/doctype/commera_trust_item/commera_trust_item.json` | **Added file** (JSON takes no comment). The child table `Commera Trust Item` (label and icon) of the shop's promises on the product page; read by `commera/webshop_catalog/trust.py` only when `commera_trust_items` is on. | Keep ours; upstream has no such doctype. |
| `commera/commera_ecommerce/sidebar/commera_ecommerce/commera_ecommerce.json` | One row, `Commera Old Address`, after `Commera Menu`. The row `Footer Section Config` is removed (the site editor holds the footer; the document stays for the update that copies it). | Keep both changes, then run `python3 commera/desk_workspaces.py`. |
| `commera/commera_ecommerce/workspace/commera_ecommerce/commera_ecommerce.json` | **Added file** (JSON takes no comment), written from the sidebar by `commera/desk_workspaces.py` | Never edit it by hand: run the generator. |
| `commera/commera_ecommerce/doctype/commera_old_address/commera_old_address.json` | **Added file** (JSON takes no comment). The addresses the shop used to serve, answered 301 by `commera/old_addresses.py` | Nothing upstream to merge with. |
| `commera/shop_themes/doctype/shop_theme_settings/shop_theme_settings.json` | `header_menu` and `footer_menu` link to `Site Menu` (Builder's menus) instead of `Commera Menu`: the shop's menus are edited in the one site editor. Where the Builder has no `Site Menu` (the Builder upstream), `site_menus.point_places_at_menus` gives the two fields their former option again, at every install and migrate | Keep the two options, and `modified` newer than upstream's. |
| `commera/commera_ecommerce/doctype/commera_settings/commera_settings.json` | The check `search_supplier_references` (tab Search): a supplier's reference typed whole finds the product (`commera/search/references.py`). Off by default. The HTML field `footer_editor` and its section break are removed: the footer editor of this form is gone, the site editor holds the footer (the hidden table `footer_sections` stays, the update that copies the old columns reads it) | The `Commera Admin` permission row is `read` + `write` (upstream: `read` only): the dashboard saves the settings as the shop owner, who is not a Website Manager (`commera/roles.py`). Upstream dropped the row of the role `All`, and its desk forms read the settings through `get_form_settings`. | Keep the field after `search_content_fields`, keep the footer editor out, keep `write` for `Commera Admin`. |
| `commera/commera_ecommerce/doctype/commera_email/commera_email.json` | The option `newsletter_confirmation` of the field `email_type` (the double opt-in mail of the newsletter), next to upstream's `quote_ready`. | Keep both options. |
| `commera/commera_ecommerce/doctype/commera_collection/commera_collection.json` | `Commera Admin` creates, writes and deletes collections (upstream: read and export only, so a merchant without System Manager could not even rename one in the dashboard) | Keep the three rights on the `Commera Admin` row, and `modified` newer than upstream's. |
| `commera/commera_ecommerce/doctype/commera_cart_line/commera_cart_line.json` | The field `warehouse` (Stock Source, read only) after `qty`: the stock a cart line is sold from when a product is held in two (the store, a supplier). Read and written by `commera/webshop_catalog/sources.py` through the engine of `webshop` (`multi_warehouse`) | Keep the field; `modified` newer than upstream's, so `bench migrate` reloads the child table. |
| `commera/shop_themes/doctype/commera_standard_settings/commera_standard_settings.json` | The field `color_scheme` (Colour Scheme) is `hidden`: the storefront is light only, `themes/commera_standard/components/base.html` ignores the choice (our Builder pages have no dark mode, so a dark shop sat next to light pages of the same site). | Keep `hidden` while the shop is light only. When dark mode comes back, for the shop and the Builder together, remove it and restore the script of `base.html` (marked there). |
| `commera/themes/commera_standard/sections/main_product.json` | The setting `show_reviews` (Show reviews, on by default): the reviews section of the product page (`components/product_reviews.html`). JSON takes no comment. | Keep the row of the setting. |
| `commera/themes/commera_standard/sections/main_collection.json`, `commera/themes/commera_standard/sections/main_search.json` | The setting `columns` (Products per row on desktop) offers 2, 3, 4 and 5 (upstream: 3 and 4), and the setting `columns_mobile` (Products per row on phones, 1 or 2, default 2) is added: `components/product_grid.html` reads both. JSON takes no comment. | Keep the options of `columns` and the row of `columns_mobile`. |
| `commera/commera_swiss_payments/doctype/payrexx_gateway_settings/payrexx_gateway_settings.json` | **Added file** (JSON takes no comment). A single doctype with one field, `enabled`: the switch of this Swiss gateway; its credentials stay in the payments app. | Nothing upstream to merge with. |
| `commera/commera_swiss_payments/doctype/wallee_gateway_settings/wallee_gateway_settings.json` | **Added file** (JSON takes no comment). A single doctype with one field, `enabled`: the switch of this Swiss gateway; its credentials stay in the payments app. | Nothing upstream to merge with. |
| `commera/commera_swiss_payments/doctype/twint_gateway_settings/twint_gateway_settings.json` | **Added file** (JSON takes no comment). A single doctype with one field, `enabled`: the switch of this Swiss gateway; its credentials stay in the payments app. | Nothing upstream to merge with. |
| `commera/commera_b2b/doctype/transfer_before_shipping_payment_settings/transfer_before_shipping_payment_settings.json` | **Added file** (JSON takes no comment). The settings of one offline payment method: audience, payment terms. | Nothing upstream to merge with. |
| `commera/commera_b2b/doctype/on_account_payment_settings/on_account_payment_settings.json` | **Added file** (JSON takes no comment). The settings of one offline payment method: audience, payment terms. | Nothing upstream to merge with. |
| `commera/commera_loyalty/doctype/commera_gift_card_settings/commera_gift_card_settings.json` | **Added file** (JSON takes no comment). The settings of the shop's gift cards: the item sold as a card, the amounts offered, how long a card is valid, the e-mails. The cards themselves stay ERPNext's `Coupon Code`. | Nothing upstream to merge with. |
| `commera/commera_loyalty/doctype/commera_loyalty_settings/commera_loyalty_settings.json` | **Added file** (JSON takes no comment). Whether the shop shows and takes loyalty points, the program it estimates with, and whether visitors see it. The points themselves stay ERPNext's. | Nothing upstream to merge with. |
| `commera/modules.txt` | Two lines, `Commera Swiss Payments` and `Commera B2B`, the modules of the Swiss gateways and of the offline payments (a module list takes no comment). | Keep the lines. |
| `biome.json` | The ignore list also names `public/js/lib/**/*` and `**/scripts/lib/**/*`: our vendored libraries live in `lib/`, not `vendor/` (the web server denies `/vendor/` paths). | Keep both lines next to upstream's `vendor` ones; drop them with the rename. |

### Contracts (read by `fork_contracts.py`)

What the merge of 2026-12-18 decided on purpose, and what the next upstream merge must not undo without saying so.

| Contract | Rule | Pattern | Why |
| --- | --- | --- | --- |
| `commera/hooks.py` | absent | `^before_install\s*=` | Installing Commera must not switch Webshop off: every instance carries the same apps and a client keeps Webshop until its own move is decided (upstream: `before_install = switch_off_webshop`). |
| `commera/hooks.py` | present | `^builder_agent_workspace\s*=` | Bob reaches Commera through Builder's workspace hook (guide, tools, theme-page context), never through the deprecated hooks. |
| `commera/hooks.py` | absent | `^builder_agent_tools\s*=` | The deprecated Builder hook runs the tools of a second, older registry: Builder warns and would offer them twice. |

### Build artifacts — mark the SOURCE, never the artifact

These are committed **outputs**. A marker written into them is erased by the next build, so they stay unmarked,
and the checker skips them because this table is headed `Artifact`, the only word it reads.

| Artifact | Produced by | Source that carries the marker |
|---|---|---|
| `commera/vendor/bwh_payments_core/**` | `pip download --no-deps --python-version 3.14 --only-binary=:all: bwh-payments-core==X`, unzipped here (recipe and version: `commera/vendor/bwh_payments_core/VENDORED.md`) | each `.py` carries the one marker line of the vendored copy; the only edits to the wheel's code are marked where they stand (`connectors/stripe/live.py`, `connectors/mpesa/gateway.py`) and `pyproject.toml` (the floor) |
| `commera/public/commera/**`, `commera/www/commera.html` | `vite build` in `dashboard/` (`buildConfig.outDir`, `indexHtmlPath`), committed by `.github/workflows/build-frontend.yml` | `dashboard/vite.config.js` (marked: no sourcemaps) and `.gitignore` (marked: the ignores are commented out on purpose) |
| `commera/public/plugin-host/**` | the `commera-shared-runtime` plugin of `dashboard/vite.config.js` | the same two files |
| `commera/public/core_plugins/**` | `node core_plugins/build.js <app>`, run by `dashboard/buildPlugins.js` | `.gitignore` (marked) |
| `commera/public/builder_plugins/**` | `vite build` in `commera/builder_plugin/` | `.gitignore` (marked) |
| `commera/public/css/tailwind.css` | `yarn tailwind:build` | `.gitignore` (marked) and `package.json` (above) |
| `commera/public/themes/commera_standard/tailwind.output.css` | `build:commera_standard` in `commera/themes/` (upstream commits it too) | the theme templates that use a new class (marked). At a merge, rebuild it rather than resolve its one line. |
