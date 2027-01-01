# //// Neoffice — added file (no upstream equivalent)
"""A site runs Commera only once its site_config says `commera_active: 1`; until then the app is installed but asleep.
Its hooks, data patches, web pages, templates and whitelisted methods are hidden, and an install or migrate syncs its doctypes alone."""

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
		# //// Neoffice: what the shop owns, read by neoffice_theme to hide it from a site that has not switched it on. It
		# //// must stay readable on exactly such a site, or the shop could not say what to hide.
		"neoffice_trade_footprint",
		# //// Neoffice: a refusal given to the shop holds once the shop is switched off.
		"neoffice_refuses_messages",
		# //// Neoffice: the desk space the webshop leaves is looked after everywhere; the rest of it asks `is_active` first.
		"after_migrate",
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
	"""Keep a sleeping site from running Commera's data patches, syncing its reports, print formats, pages and dashboards, and serving its web pages."""
	import frappe.model.sync as sync
	import frappe.modules.patch_handler as patch_handler

	from commera.neoffice_patches import RUN_ASLEEP, with_ours

	original = patch_handler.get_patches_from_app
	if getattr(original, "commera_dormant", False):
		return

	def get_patches_from_app(app, patch_type=None):
		if app != APP:
			return original(app, patch_type)
		patches = original(app, patch_type)
		if is_active():
			return with_ours(patches, patch_type)
		return [patch for patch in patches if patch.split()[0] in RUN_ASLEEP]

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
	hide_web_pages(package)
	hide_templates()
	hide_methods()


def hide_methods():
	"""Frappe lets a visitor call any whitelisted function, `/api/method/commera.api.storefront.auth.send_signup_code` included."""
	for name in ("whitelisted", "guest_methods"):
		current = getattr(frappe, name)
		if getattr(current, "commera_dormant", False):
			continue

		class SleepingMethods(type(current)):
			commera_dormant = True

			def __contains__(self, method):
				return super().__contains__(method) and (is_active() or not belongs_to_app(method))

		setattr(frappe, name, SleepingMethods(current))


def belongs_to_app(method) -> bool:
	module = getattr(method, "__module__", None) or ""
	return module == APP or module.startswith(APP + ".")


def hide_web_pages(package: str):
	"""Frappe looks for a web page in the last installed app first: a sleeping Commera would answer `/`, `/404` and `/sitemap.xml`.
	Awake, it leaves the site its own not-found page until the webshop's shop is taken over."""
	from frappe.website import router
	from frappe.website.page_renderers.template_page import TemplatePage

	original_options = TemplatePage.get_index_path_options

	def get_index_path_options(search_path):
		if (os.path.abspath(search_path) + os.sep).startswith(package) and not serves_page(search_path):
			return iter(())
		return original_options(search_path)

	TemplatePage.get_index_path_options = staticmethod(get_index_path_options)
	original_pages = router.get_pages_from_path

	def get_pages_from_path(start, app, app_path):
		return {} if app == APP and not is_active() else original_pages(start, app, app_path)

	router.get_pages_from_path = get_pages_from_path


def serves_page(path: str) -> bool:
	"""Whether Commera answers with this page of its own, asked by its address or by the name of its template."""
	if not is_active():
		return False
	if os.path.splitext(os.path.basename(path))[0] != "404":
		return True
	from commera.webshop_catalog import takeover  # this file is loaded before any site is

	return not takeover.is_awaited()


def hide_templates():
	"""Frappe also finds a template by its bare name in the last installed app first: `www/404.html` would be Commera's."""
	import frappe.utils.jinja as jinja
	from jinja2 import BaseLoader, ChoiceLoader, TemplateNotFound

	from commera.neoffice_templates import NAMES_OF_OTHER_APPS, OwnTemplates

	class SleepingLoader(BaseLoader):
		def __init__(self, loader):
			self.loader = loader

		def get_source(self, environment, template):
			if serves_page(template) and template not in NAMES_OF_OTHER_APPS:
				return self.loader.get_source(environment, template)
			raise TemplateNotFound(template)

		def list_templates(self):
			return self.loader.list_templates() if is_active() else []

	class NotFoundPage(BaseLoader):
		"""Frappe 16 keeps a compiled template until its file changes: this one changes when the shop is taken over too."""

		def __init__(self, loaders):
			self.loader = ChoiceLoader(loaders)

		def get_source(self, environment, template):
			if template != "www/404.html":
				raise TemplateNotFound(template)
			ours = serves_page(template)
			source, path, is_current = self.loader.get_source(environment, template)
			return source, path, lambda: is_current() and serves_page(template) == ours

		def list_templates(self):
			return []  # the loaders after it name them all

	original = jinja.get_jloader

	def get_jloader():
		loader = original()
		if not getattr(loader, "commera_dormant", False):
			loader.loaders[:] = [
				SleepingLoader(OwnTemplates(each)) if getattr(each, "package_name", None) == APP else each
				for each in loader.loaders
			]
			for each in loader.loaders:
				if APP in getattr(each, "mapping", {}):
					each.mapping[APP] = OwnTemplates(each.mapping[APP])
			loader.loaders.insert(0, NotFoundPage(loader.loaders[:]))
			loader.commera_dormant = True
		return loader

	jinja.get_jloader = get_jloader
	frappe.get_jloader = get_jloader


def is_doctype_file(path: str, start_path: str) -> bool:
	"""True for a doctype definition: the first folder under the module is `doctype`, not `report` or `print_format`."""
	return os.path.relpath(path, start_path).split(os.sep)[0] == "doctype"


def clear_pages_cache():
	"""Frappe keeps the list of web pages it served last, and builds it from the apps that are awake."""
	frappe.cache.delete_value("website_pages")


def activate():
	"""Switch Commera on for the site in hand and do what a first install does. Safe to run again."""
	import frappe.modules.patch_handler as patch_handler
	from frappe.core.doctype.scheduled_job_type.scheduled_job_type import sync_jobs
	from frappe.installer import update_site_config
	from frappe.model.sync import sync_for
	from frappe.utils.dashboard import sync_dashboards

	update_site_config(ACTIVE_KEY, 1)
	frappe.clear_cache()
	clear_pages_cache()
	sync_for(APP, force=1)
	sync_dashboards(APP)
	hooks = frappe.get_hooks(app_name=APP)
	for path in hooks.get("after_install", []):
		frappe.get_attr(path)()
	for path in hooks.get("after_app_install", []):
		frappe.get_attr(path)(APP)
	sync_jobs()
	from commera.patches import give_the_gift_card_its_price_back as give_the_price_back
	from commera.patches import move_the_condition_to_the_website_item as move_the_condition

	never_moved = not frappe.db.exists("Patch Log", {"patch": move_the_condition.__name__})
	# A first install marks the app's patches as done instead of running them: so does this.
	for patch in patch_handler.get_patches_from_app(APP):
		if not frappe.db.exists("Patch Log", {"patch": patch}):
			frappe.get_doc({"doctype": "Patch Log", "patch": patch}).insert(ignore_permissions=True)
	for path in hooks.get("after_migrate", []):
		frappe.get_attr(path)()
	# While the shop slept its hooks did too: an item may have changed group unseen, and the patch is marked done above.
	from commera.webshop_catalog.page_groups import follow_all_items

	follow_all_items()
	# The Items of a former webshop may alone name its used units. Once: the merchant's word then holds.
	if never_moved:
		move_the_condition.execute()
	give_the_price_back.execute()  # what a takeover noted before the sleep, or nothing
	frappe.db.commit()
	frappe.clear_cache()
	clear_pages_cache()


def deactivate():
	"""Put the site in hand back to sleep. What activation seeded stays in the database."""
	from frappe.installer import update_site_config

	update_site_config(ACTIVE_KEY, 0)
	frappe.clear_cache()
	clear_pages_cache()
