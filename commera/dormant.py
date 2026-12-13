# //// Neoffice — added file (no upstream equivalent)
"""A site runs Commera only once its site_config says `commera_active: 1`; until then the app is installed but asleep.
Its hooks and data patches are hidden, and an install or migrate syncs its doctypes alone."""

import os

import frappe

ACTIVE_KEY = "commera_active"
APP = "commera"

# Read by Frappe for this app alone, or describing it: a sleeping site still sees them.
ALWAYS_VISIBLE = frozenset(
	{
		"app_name",
		"app_title",
		"app_publisher",
		"app_description",
		"app_email",
		"app_license",
		"required_apps",
		"before_uninstall",
	}
)


def is_active() -> bool:
	"""True when the site in hand has switched Commera on. Without a site (no `conf`) nothing is hidden."""
	conf = getattr(frappe.local, "conf", None)
	return True if conf is None else bool(conf.get(ACTIVE_KEY))


def visible_names(names) -> list[str]:
	"""The module-level names of `commera.hooks` that Frappe may read as hooks on the site in hand."""
	if is_active():
		return sorted(names)
	return sorted(name for name in names if name in ALWAYS_VISIBLE or name.startswith("__"))


def install():
	"""Keep a sleeping site from running Commera's data patches, and from syncing its reports, print formats, pages and dashboards."""
	import frappe.model.sync as sync
	import frappe.modules.patch_handler as patch_handler

	original = patch_handler.get_patches_from_app
	if getattr(original, "commera_dormant", False):
		return

	def get_patches_from_app(app, *args, **kwargs):
		return [] if app == APP and not is_active() else original(app, *args, **kwargs)

	get_patches_from_app.commera_dormant = True
	patch_handler.get_patches_from_app = get_patches_from_app

	original_files = sync.get_doc_files
	package = os.path.dirname(os.path.abspath(__file__)) + os.sep

	def get_doc_files(files, start_path, *args, **kwargs):
		known = list(files or [])
		found = original_files(files, start_path, *args, **kwargs)
		if is_active() or not (os.path.abspath(start_path) + os.sep).startswith(package):
			return found
		kept = known + [path for path in found if path not in known and is_doctype_file(path, start_path)]
		found[:] = kept
		return found

	sync.get_doc_files = get_doc_files

	import frappe.utils.dashboard as dashboard

	original_records = dashboard.make_records_in_module

	def make_records_in_module(app, module, *args, **kwargs):
		if app != APP or is_active():
			return original_records(app, module, *args, **kwargs)

	dashboard.make_records_in_module = make_records_in_module


def is_doctype_file(path: str, start_path: str) -> bool:
	"""True for a doctype definition: the first folder under the module is `doctype`, not `report` or `print_format`."""
	return os.path.relpath(path, start_path).split(os.sep)[0] == "doctype"


def activate():
	"""Switch Commera on for the site in hand and do what a first install does. Safe to run again."""
	import frappe.modules.patch_handler as patch_handler
	from frappe.core.doctype.scheduled_job_type.scheduled_job_type import sync_jobs
	from frappe.installer import update_site_config
	from frappe.model.sync import sync_for
	from frappe.utils.dashboard import sync_dashboards

	update_site_config(ACTIVE_KEY, 1)
	frappe.clear_cache()
	sync_for(APP, force=1)
	sync_dashboards(APP)
	hooks = frappe.get_hooks(app_name=APP)
	for path in hooks.get("after_install", []):
		frappe.get_attr(path)()
	for path in hooks.get("after_app_install", []):
		frappe.get_attr(path)(APP)
	sync_jobs()
	# A first install marks the app's patches as done instead of running them: so does this.
	for patch in patch_handler.get_patches_from_app(APP):
		if not frappe.db.exists("Patch Log", {"patch": patch}):
			frappe.get_doc({"doctype": "Patch Log", "patch": patch}).insert(ignore_permissions=True)
	for path in hooks.get("after_migrate", []):
		frappe.get_attr(path)()
	frappe.db.commit()
	frappe.clear_cache()


def deactivate():
	"""Put the site in hand back to sleep. What activation seeded stays in the database."""
	from frappe.installer import update_site_config

	update_site_config(ACTIVE_KEY, 0)
	frappe.clear_cache()
