# //// Neoffice — added file (no upstream equivalent)
"""Frappe 15 compatibility layer for Commera (it targets Frappe 16), applied at import of the package.
Each part adds a name only when Frappe lacks it, so Frappe 16 is untouched. To remove when the fleet runs Frappe 16."""

import re
import sys
import types
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache, wraps

import frappe

from commera.dormant import is_active

NUMBER_FORMAT_MAP = {
	"#,###.##": (".", ",", 2),
	"#.###,##": (",", ".", 2),
	"# ###.##": (".", " ", 2),
	"# ###,##": (",", " ", 2),
	"#'###.##": (".", "'", 2),
	"#, ###.##": (".", ", ", 2),
	"#,##,###.##": (".", ",", 2),
	"#,###.###": (".", ",", 3),
	"#.###": ("", ".", 0),
	"#,###": ("", ",", 0),
	"#.########": (".", "", 8),
}


@dataclass
class NumberFormat:
	precision: int
	decimal_separator: str
	thousands_separator: str
	string: str

	@classmethod
	def from_string(cls, number_format: str) -> "NumberFormat":
		decimal_separator, thousands_separator, precision = NUMBER_FORMAT_MAP[number_format]
		return cls(
			precision=precision,
			decimal_separator=decimal_separator,
			thousands_separator=thousands_separator,
			string=number_format,
		)

	def __str__(self) -> str:
		return self.string


def _install(name: str, **attrs):
	"""Register a module under a dotted name and hang it on its parent package."""
	module = types.ModuleType(name)
	module.__dict__.update(attrs)
	sys.modules[name] = module
	parent, _, child = name.rpartition(".")
	setattr(sys.modules[parent], child, module)
	return module


def _has(module_name: str, attr: str | None = None) -> bool:
	try:
		module = __import__(module_name, fromlist=["_"])
	except ImportError:
		return False
	return attr is None or hasattr(module, attr)


def _payments_core():
	"""`bwh-payments-core` is published for Python 3.14 only; where it is not installed, load the copy shipped here."""
	import importlib.util
	import pathlib

	if importlib.util.find_spec("bwh_payments_core"):
		return
	path = pathlib.Path(__file__).parent / "vendor" / "bwh_payments_core"
	spec = importlib.util.spec_from_file_location(
		"bwh_payments_core", path / "__init__.py", submodule_search_locations=[str(path)]
	)
	module = importlib.util.module_from_spec(spec)
	sys.modules["bwh_payments_core"] = module
	spec.loader.exec_module(module)


def _desk_app_pattern():
	import frappe.apps

	if not hasattr(frappe.apps, "DESK_APP_PATTERN"):
		# Frappe 16 serves the desk at /desk, Frappe 15 at /app.
		frappe.apps.DESK_APP_PATTERN = re.compile(r"^/(app|desk)(/.*)?$")


def _number_format_and_locale():
	if not _has("frappe.utils.number_format", "NumberFormat"):
		import frappe.utils

		_install("frappe.utils.number_format", NUMBER_FORMAT_MAP=NUMBER_FORMAT_MAP, NumberFormat=NumberFormat)

	if _has("frappe.locale", "get_number_format"):
		return

	def get_locale_value(key, language=None):
		lang = language or frappe.local.lang
		value = None
		# The Language doctype of Frappe 15 has none of the four format fields: the System Settings default applies.
		if lang and frappe.get_meta("Language").has_field(key):
			value = frappe.get_cached_doc("Language", lang).get(key)
		return value or frappe.db.get_default(key)

	def get_number_format(language=None):
		return NumberFormat.from_string(get_locale_value("number_format", language) or "#,###.##")

	_install(
		"frappe.locale",
		get_locale_value=get_locale_value,
		get_number_format=get_number_format,
		get_date_format=lambda language=None: get_locale_value("date_format", language) or "yyyy-mm-dd",
		get_time_format=lambda language=None: get_locale_value("time_format", language) or "HH:mm:ss",
		get_first_day_of_the_week=lambda language=None: get_locale_value("first_day_of_the_week", language)
		or "Sunday",
	)


def _client_cache():
	# //// Neoffice — another app may have grafted a `frappe.client_cache` with `delete_value` only; add `get_doc`.
	client_cache = getattr(frappe, "client_cache", None)
	if client_cache is not None:
		if not hasattr(client_cache, "get_doc"):
			type(client_cache).get_doc = lambda self, doctype, name=None: frappe.get_cached_doc(doctype, name)
		return

	class ClientCache:
		def get_doc(self, doctype, name=None):
			return frappe.get_cached_doc(doctype, name)

		def delete_value(self, keys, *args, **kwargs):
			"""Frappe 16 caches a table's columns in `table_columns::<table>`; Frappe 15 in a hash."""
			for key in [keys] if isinstance(keys, str) else keys:
				if key.startswith("table_columns::"):
					frappe.cache.hdel("table_columns", key.split("::", 1)[1])
			return frappe.cache.delete_value(keys, *args, **kwargs)

		def __getattr__(self, name):
			return getattr(frappe.cache, name)

	frappe.client_cache = ClientCache()


def _cloud_settings():
	# Not a Frappe Cloud site: the Commera cloud link then returns early everywhere.
	if not _has("frappe.integrations.frappe_providers.cloud_settings"):
		_install(
			"frappe.integrations.frappe_providers.cloud_settings",
			PilotClient=None,
			is_v2_site=lambda: False,
			# Other apps (Helpdesk, CRM) import this module at request time and call these two: a stub without them
			# turned every page of the Helpdesk into an error 500 (the Helpdesk reads `cloud_settings` as present).
			get_boot_context=lambda: {"enabled": False},
			is_cloud_settings_enabled=lambda: False,
		)


def _automation_engine():
	"""Frappe 16 ships an automation engine (`frappe.automation_engine`, the doctype Automation Flow); Frappe 15 has none.
	Commera emits its abandoned checkout events to it. Without the engine no flow exists to hear them: emit nothing."""
	if not _has("frappe.automation_engine"):
		_install("frappe.automation_engine", is_enabled=lambda: False, emit=lambda *args, **kwargs: None)


def _redis_pickle_protocol():
	"""Frappe 16 names the pickle protocol of its cache values (`frappe.utils.redis_wrapper.DEFAULT_PICKLE_PROTOCOL`);
	the variant jobs compare and swap those values by their bytes. Frappe 15 pickles with the interpreter's default,
	so that is the protocol its cache holds."""
	import pickle

	from frappe.utils import redis_wrapper

	if not hasattr(redis_wrapper, "DEFAULT_PICKLE_PROTOCOL"):
		redis_wrapper.DEFAULT_PICKLE_PROTOCOL = pickle.DEFAULT_PROTOCOL


def has_automation_engine() -> bool:
	"""True where Frappe has the automation engine (Frappe 16); the stub of `_automation_engine` does not count."""
	import importlib

	try:
		importlib.import_module("frappe.automation_engine.runner")
	except ImportError:
		return False
	return True


def _http_cache():
	import frappe.utils.caching as caching

	if hasattr(caching, "http_cache"):
		return

	def http_cache(
		*, public: bool = False, max_age: int | None = None, stale_while_revalidate: int | None = None
	):
		parts = ["public" if public else "private"]
		if max_age is not None:
			parts.append(f"max-age={max_age}")
		if stale_while_revalidate is not None:
			parts.append(f"stale-while-revalidate={stale_while_revalidate}")
		header = ",".join(parts)

		def outer(func):
			qualified_name = f"{func.__module__}.{func.__name__}"

			@wraps(func)
			def inner(*args, **kwargs):
				ret = func(*args, **kwargs)
				# Frappe 15 has no frappe.local.response_headers: without it the response is simply not marked cacheable.
				headers = getattr(frappe.local, "response_headers", None)
				if (
					headers is not None
					and frappe.request
					and frappe.request.method == "GET"
					and qualified_name in frappe.request.path
				):
					headers.set("Cache-Control", header)
				return ret

			return inner

		return outer

	caching.http_cache = http_cache


def _get_controller():
	import frappe.model.base_document as base_document

	if not hasattr(base_document, "get_controller"):
		from frappe.model.document import get_controller

		base_document.get_controller = get_controller


def _extended_doctype_classes():
	"""Frappe 16 mixes the classes of the `extend_doctype_class` hook into a doctype's controller; Frappe 15 has no such hook."""
	import frappe.model.document as document

	if hasattr(document, "_get_extended_class"):
		return
	import_controller = document.import_controller

	def import_extended_controller(doctype):
		controller = import_controller(doctype)
		extensions = frappe.get_hooks("extend_doctype_class", {}).get(doctype)
		# An app with a hook for each version (the CRM: `override_doctype_class` on Frappe 15) already mixed its class in: put in
		# front a second time, Python finds no order for the bases and every Data Import answers 500 (maintenance#4297).
		mixins = [frappe.get_attr(path) for path in reversed(extensions or ())]
		mixins = tuple(mixin for mixin in mixins if not issubclass(controller, mixin))
		return _extended_class((*mixins, controller)) if mixins else controller

	document.import_controller = import_extended_controller


@cache
def _extended_class(bases):
	base = bases[-1]
	return type(
		f"Extended{base.__name__}",
		bases,
		{"__reduce__": _reduce_extended_instance, "__module__": base.__module__},
	)


def _reduce_extended_instance(doc):
	return (_rebuild_extended_instance, (type(doc).__bases__,), doc.__getstate__())


def _rebuild_extended_instance(bases):
	extended = _extended_class(bases)
	return extended.__new__(extended)


def _resolve_redirect():
	"""Frappe 16 applies no redirect rule to a path whose cached answer is `False`; Frappe 15 tests only for a rule."""
	import inspect

	import frappe.website.path_resolver as path_resolver

	original = path_resolver.resolve_redirect
	if "redirect_to is False" in inspect.getsource(original):
		return

	@wraps(original)
	def resolve_redirect(path, query_string=None):
		if is_active() and frappe.cache.hget("website_redirects", path or "/") is False:
			return None
		return original(path, query_string)

	path_resolver.resolve_redirect = resolve_redirect


def _value_cache_on_document_change():
	"""Frappe 16 drops a doctype's cached `get_value` results when one of its documents changes; Frappe 15 does not."""
	import inspect

	original = frappe.clear_document_cache
	if "value_cache" in inspect.getsource(original):
		return

	@wraps(original)
	def clear_document_cache(doctype, name=None):
		cache = getattr(getattr(frappe.local, "db", None), "value_cache", None) if is_active() else None
		for key in [
			key for key in cache or () if key == doctype or (isinstance(key, tuple) and key[0] == doctype)
		]:
			del cache[key]
		return original(doctype, name)

	frappe.clear_document_cache = clear_document_cache


def _meta_valid_fields():
	"""Frappe 16 names `Meta.get_valid_columns` `get_valid_fields`; the old name now goes through the new one."""
	from frappe.model.meta import Meta

	if hasattr(Meta, "get_valid_fields"):
		return
	Meta.get_valid_fields = Meta.get_valid_columns
	Meta.get_valid_columns = lambda self: self.get_valid_fields()


def _transaction_control():
	"""Frappe 16 makes commit and rollback do nothing while `_disable_transaction_control` is above 0."""
	import inspect

	from frappe.database.database import Database

	if "_disable_transaction_control" in inspect.getsource(Database.commit):
		return
	commit, rollback = Database.commit, Database.rollback
	Database._disable_transaction_control = 0

	def commit_unless_disabled(self, *args, **kwargs):
		if not self._disable_transaction_control:
			return commit(self, *args, **kwargs)

	def rollback_unless_disabled(self, *args, save_point=None, **kwargs):
		if save_point or not self._disable_transaction_control:
			return rollback(self, *args, save_point=save_point, **kwargs)

	Database.commit = commit_unless_disabled
	Database.rollback = rollback_unless_disabled


def _sqlite_search():
	import importlib.util
	import pathlib

	import frappe.search.sqlite_search as native

	if hasattr(native, "MAX_RERANK_CANDIDATES"):
		return
	path = pathlib.Path(__file__).parent / "frappe16_sqlite_search.py"
	spec = importlib.util.spec_from_file_location("frappe.search.sqlite_search", path)
	module = importlib.util.module_from_spec(spec)
	sys.modules["frappe.search.sqlite_search"] = module
	spec.loader.exec_module(module)
	# //// Neoffice — a search class (Raven, Helpdesk...) imported before this shim replaced the module extends the native
	# `SQLiteSearch`, and the shim's `get_search_classes()` refused it (`must extend SQLiteSearch`): every document deletion
	# failed. To remove when the fleet runs Frappe 16.
	# Classes already imported (Raven, Helpdesk...) extend the native base: move them onto the copy, so one base serves
	# every search class, whatever the import order.
	for search_class in native.SQLiteSearch.__subclasses__():
		search_class.__bases__ = tuple(
			module.SQLiteSearch if base is native.SQLiteSearch else base for base in search_class.__bases__
		)
	frappe.search.sqlite_search = module


def import_shop_themes():
	"""`importable_doctypes` is a Frappe 16 hook key: Frappe 15 never imports the Shop Theme records on install or migrate."""
	if int(frappe.__version__.split(".")[0]) >= 16:
		return
	import pathlib

	from frappe.modules.import_file import import_file_by_path

	for path in sorted((pathlib.Path(__file__).parent / "shop_themes" / "shop_theme").glob("*/*.json")):
		import_file_by_path(str(path), force=True, ignore_version=True)


def _document_methods():
	from frappe.model.document import Document

	if not hasattr(Document, "get_value_before_save"):

		def get_value_before_save(self, fieldname):
			previous = self.get_doc_before_save()
			if not previous:
				return
			return previous.get(fieldname)

		Document.get_value_before_save = get_value_before_save


def _only_for_as_in_frappe_16(roles, message=False):
	"""`frappe.only_for` without the bypass Frappe 15 grants while tests run (`flags.in_test`): Frappe 16 has none, and
	the permission tests of Commera rely on the refusal."""
	if frappe.local.session.user == "Administrator":
		return
	if isinstance(roles, str):
		roles = (roles,)
	if set(roles).isdisjoint(frappe.get_roles()):
		if not message:
			raise frappe.PermissionError
		frappe.throw(
			frappe._("This action is only allowed for {}").format(
				", ".join(frappe.bold(frappe._(role)) for role in roles)
			),
			frappe.PermissionError,
			frappe._("Not Permitted"),
		)


def _transaction_control_in_document_hooks(test_class):
	# //// Neoffice — Frappe 16 makes commit and rollback do nothing inside a document event hook; Frappe 15 commits for real,
	# which keeps what the class's earlier tests made. Until the class ends, a hook's commit and rollback do nothing here too.
	import inspect
	import sys
	from unittest.mock import patch

	import frappe.model.document as document
	from frappe.database.database import Database

	if "_disable_transaction_control" in inspect.getsource(document):
		return

	def inside_a_document_hook():
		frame = sys._getframe(2)
		while frame:
			# `f` is bound only while a hook runs; the document's own controller method runs before the loop.
			if (
				frame.f_code.co_name == "runner"
				and frame.f_code.co_filename == document.__file__
				and "f" in frame.f_locals
			):
				return True
			frame = frame.f_back
		return False

	commit, rollback = Database.commit, Database.rollback

	def commit_outside_hooks(self, *args, **kwargs):
		if not inside_a_document_hook():
			return commit(self, *args, **kwargs)

	def rollback_outside_hooks(self, *args, save_point=None, **kwargs):
		if save_point or not inside_a_document_hook():
			return rollback(self, *args, save_point=save_point, **kwargs)

	for name, replacement in (("commit", commit_outside_hooks), ("rollback", rollback_outside_hooks)):
		replaced = patch.object(Database, name, replacement)
		replaced.start()
		test_class.addClassCleanup(replaced.stop)


def is_commera_test(test_class) -> bool:
	return test_class.__module__.split(".")[0] == "commera"


def _test_base_classes():
	# //// Neoffice — Frappe 16 names its test base classes IntegrationTestCase / UnitTestCase, gives them `patch_hooks` and
	# `change_settings` (plain functions in Frappe 15), and does not skip `only_for` during tests as Frappe 15 does.
	from unittest.mock import patch

	import frappe.tests as frappe_tests

	if int(frappe.__version__.split(".")[0]) >= 16:
		return
	from frappe.tests.utils import FrappeTestCase
	from frappe.tests.utils import change_settings as change_settings_function
	from frappe.tests.utils import patch_hooks as patch_hooks_function

	# //// Neoffice — our Frappe fork already names FrappeTestCase `IntegrationTestCase`, bare: extend that one, and keep
	# //// the Frappe 16 behaviours to Commera's own test classes so another app's suite runs as before.
	base = getattr(frappe_tests, "IntegrationTestCase", FrappeTestCase)

	class IntegrationTestCase(base):
		patch_hooks = staticmethod(patch_hooks_function)
		change_settings = staticmethod(change_settings_function)

		@contextmanager
		def assertQueryCount(self, count, query_type=None):
			queries = []

			def sql_with_count(*args, **kwargs):
				result = original_sql(*args, **kwargs)
				queries.append(str(args[0].last_query))
				return result

			original_sql = frappe.db.__class__.sql
			frappe.db.__class__.sql = sql_with_count
			try:
				yield
				if query_type:
					queries[:] = [
						q for q in queries if re.match(r"\s*\(*\s*(\w+)", q)[1].lower() in query_type
					]
				self.assertLessEqual(len(queries), count, msg="Queries executed: \n" + "\n\n".join(queries))
			finally:
				frappe.db.__class__.sql = original_sql

		def run(self, result=None):
			# A test that sets `frappe.local.request` must not leave it to the next one, as in Frappe 16.
			if not is_commera_test(type(self)):
				return super().run(result)
			request = getattr(frappe.local, "request", None)
			try:
				return super().run(result)
			finally:
				if request is None:
					if hasattr(frappe.local, "request"):
						del frappe.local.request
				else:
					frappe.local.request = request

		@classmethod
		def setUpClass(cls):
			super().setUpClass()
			if not is_commera_test(cls):
				return
			# Frappe 15's own test records leave a request behind; Frappe 16 starts a class without one.
			if hasattr(frappe.local, "request"):
				del frappe.local.request
			# In the class set-up, not in `setUp`: a test class that defines its own `setUp` does not call this one.
			only_for = patch.object(frappe, "only_for", _only_for_as_in_frappe_16)
			only_for.start()
			cls.addClassCleanup(only_for.stop)
			_transaction_control_in_document_hooks(cls)

	for name in ("IntegrationTestCase", "UnitTestCase"):
		if getattr(frappe_tests, name, base) is base:
			setattr(frappe_tests, name, IntegrationTestCase)

	native = frappe_tests.IntegrationTestCase
	if native is not IntegrationTestCase and not native.__dict__.get("commera_hook_rule"):
		# //// Neoffice — a Frappe 15 that serves its own IntegrationTestCase never installs the one above: same rule here.
		set_up_class = native.setUpClass.__func__

		def set_up_class_with_the_hook_rule(cls):
			set_up_class(cls)
			_transaction_control_in_document_hooks(cls)

		native.setUpClass = classmethod(set_up_class_with_the_hook_rule)
		native.commera_hook_rule = True


def _rate_limit():
	"""Frappe 16 added `user_based` and `endpoint` to `rate_limit`; port its counter logic for the calls that use them."""
	import inspect

	import frappe.rate_limiter as rate_limiter

	original = rate_limiter.rate_limit
	# //// Neoffice — only Frappe 16's own decorator is left alone, and `endpoint` is what tells it. Suite adds `user_based`
	# to Frappe 15's before Commera loads, and Frappe 15.132 has it by itself: taken for Frappe 16, the first left every
	# method of the shop on one counter, the second refused `endpoint`, and with it every page of the site.
	parameters = inspect.signature(original).parameters
	accepts_user_based = "user_based" in parameters
	if getattr(original, "commera_counts", False) or "endpoint" in parameters:
		return

	def rate_limit(
		key=None, limit=5, seconds=24 * 60 * 60, methods="ALL", ip_based=True, endpoint=None, user_based=False
	):
		def decorator(fn):
			# /api/v2 sends no `cmd`, so Frappe 15 counted every method on one counter: a buyer who had browsed
			# was refused at the address step. The shop's methods count their own; the others stay Frappe's.
			ours = endpoint is not None or fn.__module__.startswith("commera.")
			if not ours and (accepts_user_based or not user_based):
				extra = {"user_based": user_based} if user_based else {}
				return original(key, limit, seconds, methods, ip_based, **extra)(fn)
			counter = endpoint or f"{fn.__module__}.{fn.__qualname__}"

			@wraps(fn)
			def wrapper(*args, **kwargs):
				if not frappe.request or (
					methods != "ALL"
					and frappe.request.method
					and frappe.request.method.upper() not in methods
				):
					return fn(*args, **kwargs)
				_limit = limit() if callable(limit) else limit
				ip = frappe.local.request_ip if ip_based is True else None
				user_key = frappe.form_dict.get(key, "") if key else None
				if user_based:
					user = frappe.session.user
					if user and user != "Guest":
						identity = user
					elif ip:
						identity = ip
					else:
						identity = getattr(frappe.local, "request_ip", None) or "Guest"
					if key and user_key:
						identity = f"{identity}:{user_key}"
				else:
					identity = None
					if key and ip_based:
						identity = ":".join([ip, user_key])
					identity = identity or ip or user_key
				if not identity:
					frappe.throw(frappe._("Either key, IP flag, or User flag is required."))
				cache_key = frappe.cache.make_key(f"rl:{counter}:{identity}")
				if not callable(seconds):
					cache_key += f":{seconds}".encode()
				frappe.cache.set(
					cache_key, 0, ex=seconds, nx=True
				)  # nosemgrep: frappe-cache-breaks-multitenancy
				value = frappe.cache.incrby(cache_key, 1)
				if value > _limit:
					# Frappe 15 has no frappe.local.response_headers: the Retry-After header is then left out.
					headers = getattr(frappe.local, "response_headers", None)
					if headers is not None:
						headers["Retry-After"] = str(max(frappe.cache.ttl(cache_key), 1))
					frappe.throw(
						frappe._(
							"You hit the rate limit because of too many requests. Please try after sometime."
						),
						frappe.RateLimitExceededError,
					)
				return fn(*args, **kwargs)

			return wrapper

		return decorator

	rate_limit.commera_counts = True  # //// Neoffice — never wrapped twice
	rate_limiter.rate_limit = rate_limit


def _whitelist_rate_limit():
	"""Frappe 16's `whitelist` takes `rate_limit=None`, the mark of a guest method left without a limit on purpose."""
	import inspect

	original = frappe.whitelist
	if "rate_limit" in inspect.signature(original).parameters:
		return

	def whitelist(allow_guest=False, xss_safe=False, methods=None, rate_limit=None):
		if rate_limit is not None:
			raise TypeError("Use the @rate_limit(...) decorator to rate limit a method.")
		return original(allow_guest=allow_guest, xss_safe=xss_safe, methods=methods)

	frappe.whitelist = whitelist


def _cache_get_value():
	"""Frappe 16 lets a caller skip the per-request local cache with `use_local_cache=False`."""
	import inspect

	from frappe.utils.redis_wrapper import RedisWrapper

	original = RedisWrapper.get_value
	if "use_local_cache" in inspect.signature(original).parameters:
		return

	@wraps(original)
	def get_value(self, key, generator=None, user=None, expires=False, shared=False, *, use_local_cache=True):
		if not use_local_cache:
			frappe.local.cache.pop(self.make_key(key, user, shared), None)
		return original(self, key, generator, user, expires, shared)

	RedisWrapper.get_value = get_value


def _free_items():
	"""ERPNext 15 prices a row at 0 back to its list price; a row its discount covers in full stays free, as in 16."""
	try:
		from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals
	except ImportError:
		return

	if hasattr(calculate_taxes_and_totals, "calculate_item_rate"):
		return
	original = calculate_taxes_and_totals.calculate_item_values

	@wraps(original)
	def calculate_item_values(self):
		if not is_active():
			return original(self)
		free_rows = [
			item
			for item in self.doc.items
			if not frappe.utils.flt(item.rate)
			and frappe.utils.flt(item.price_list_rate) > 0
			and not frappe.utils.flt(item.discount_percentage)
			and frappe.utils.flt(item.discount_amount) >= frappe.utils.flt(item.price_list_rate)
		]
		for item in free_rows:
			item.discount_percentage = 100
		try:
			original(self)
		finally:
			for item in free_rows:
				item.discount_percentage = 0

	calculate_taxes_and_totals.calculate_item_values = calculate_item_values


def _cache_set_value():
	"""Frappe 16 keeps a value it sets in the request's local cache even with an expiry; Frappe 15 left a stale copy."""
	import inspect

	from frappe.utils.redis_wrapper import RedisWrapper

	original = RedisWrapper.set_value
	if "if not expires_in_sec" not in inspect.getsource(original):
		return

	@wraps(original)
	def set_value(self, key, val, user=None, expires_in_sec=None, shared=False):
		result = original(self, key, val, user=user, expires_in_sec=expires_in_sec, shared=shared)
		if is_active():
			frappe.local.cache[self.make_key(key, user, shared)] = val
		return result

	RedisWrapper.set_value = set_value


def _sendmail_wrapper():
	"""`frappe.sendmail(wrapper=, add_css=)` is Frappe 16; Frappe 15 renders the body inside the call,
	so context variables carry the choices to `get_template` and `inline_style_in_html`."""
	import contextvars
	import inspect

	import frappe.email.email_body

	original = frappe.sendmail
	parameters = inspect.signature(original).parameters
	if "wrapper" in parameters and "add_css" in parameters:
		return
	chosen_wrapper = contextvars.ContextVar("commera_email_wrapper", default=None)
	chosen_css = contextvars.ContextVar("commera_email_css", default=True)
	standard = "templates/emails/standard.html"
	get_template = frappe.get_template

	@wraps(get_template)
	def get_template_with_wrapper(path, *args, **kwargs):
		override = chosen_wrapper.get()
		return get_template(override if override and path == standard else path, *args, **kwargs)

	@wraps(original)
	def sendmail(*args, wrapper=None, add_css=True, **kwargs):
		tokens = (chosen_wrapper.set(wrapper), chosen_css.set(add_css))
		# //// Neoffice — says to the theme's e-mail looks that this message brings its frame: theirs went around it, since
		# //// they draw the page before `standard.html` is asked for (neoffice_theme newsletter/email_looks.render).
		around = frappe.flags.nf_email_own_frame
		frappe.flags.nf_email_own_frame = bool(wrapper)
		try:
			return original(*args, **kwargs)
		finally:
			frappe.flags.nf_email_own_frame = around
			chosen_wrapper.reset(tokens[0])
			chosen_css.reset(tokens[1])

	frappe.get_template = get_template_with_wrapper
	frappe.sendmail = sendmail

	if "add_css" not in inspect.signature(frappe.email.email_body.inline_style_in_html).parameters:
		inline_style_in_html = frappe.email.email_body.inline_style_in_html

		@wraps(inline_style_in_html)
		def inline_style_without_css(html, add_css=None):
			if chosen_css.get() if add_css is None else add_css:
				return inline_style_in_html(html)
			from premailer import Premailer

			return Premailer(
				html=html, external_styles=None, strip_important=False, allow_loading_external_files=True
			).transform()

		frappe.email.email_body.inline_style_in_html = inline_style_without_css


def _query_or_filters():
	"""`frappe.qb.get_query(…, or_filters=…)` is Frappe 16: the Frappe 15 query engine only takes `filters`.

	Each alternative is applied on a bare query to read its condition; the conditions are then joined by OR."""
	import inspect
	from functools import reduce

	from frappe.database.query import Engine

	original = Engine.get_query
	if "or_filters" in inspect.signature(original).parameters:
		return

	@wraps(original)
	def get_query(self, *args, or_filters=None, **kwargs):
		query = original(self, *args, **kwargs)
		if not or_filters:
			return query
		if isinstance(or_filters, dict):
			alternatives = [{key: value} for key, value in or_filters.items()]
		else:
			alternatives = [[entry] if isinstance(entry, list | tuple) else entry for entry in or_filters]
		conditions = []
		for alternative in alternatives:
			self.query = frappe.qb.from_(self.table)
			self.apply_filters(alternative)
			if self.query._wheres is not None:
				conditions.append(self.query._wheres)
		self.query = query.where(reduce(lambda a, b: a | b, conditions)) if conditions else query
		return self.query

	Engine.get_query = get_query


def _query_ignore_permissions():
	"""`frappe.qb.get_query(…, ignore_permissions=False)` is Frappe 16: the Frappe 15 query engine takes no such argument
	and narrows nothing. With `False`, the conditions that `get_list` puts on a doctype (role permissions, User
	Permissions, the `permission_query_conditions` hooks) are added to the query, so the admin screens list what their
	user may read and a user who may read nothing of it is refused. Without it, or with `True`, nothing is added."""
	import inspect

	from frappe.database.query import Engine
	from frappe.desk.reportview import build_match_conditions
	from pypika.terms import Criterion

	original = Engine.get_query
	if "ignore_permissions" in inspect.signature(original).parameters:
		return

	class MatchConditions(Criterion):
		"""The conditions `build_match_conditions` wrote, as SQL on the doctype's own table."""

		def __init__(self, sql):
			super().__init__()
			self.sql = sql

		def get_sql(self, **kwargs):
			return self.sql

	@wraps(original)
	def get_query(self, table, *args, ignore_permissions=True, user=None, **kwargs):
		query = original(self, table, *args, **kwargs)
		if ignore_permissions:
			return query
		doctype = str(getattr(table, "_table_name", table)).removeprefix("tab")
		conditions = build_match_conditions(doctype, user=user)
		return query.where(MatchConditions(conditions)) if conditions else query

	Engine.get_query = get_query


def _has_permission_print_logs():
	"""`frappe.permissions.has_permission(…, print_logs=False)` is Frappe 16: it says whether a refusal explains itself
	in a message. Frappe 15 has no such argument: it prints the reasons of a refusal unless `raise_exception` is False,
	so `print_logs` is read and becomes that."""
	import inspect

	from frappe import permissions

	original = permissions.has_permission
	if "print_logs" in inspect.signature(original).parameters:
		return

	@wraps(original)
	def has_permission(*args, print_logs=None, **kwargs):
		# `raise_exception` is the fifth argument: a call that gave it by position is left as it is.
		if print_logs is not None and len(args) < 5:
			kwargs.setdefault("raise_exception", bool(print_logs))
		return original(*args, **kwargs)

	permissions.has_permission = has_permission


def _lists_with_database_query() -> bool:
	"""Frappe 16 lists with its own engine, though its `get_list` docstring still names the old module: read the call."""
	import inspect

	return "frappe.model.db_query.DatabaseQuery(" in inspect.getsource(frappe.get_list)


def _list_offset():
	"""`get_all(…, offset=n)` is Frappe 16: Frappe 15 calls it `limit_start`."""
	import inspect

	# //// Neoffice — the guard comes before the import: a Frappe that lists with its own engine has no `DatabaseQuery`
	# to import, and importing it first made Commera unimportable there.
	if not _lists_with_database_query():
		return

	from frappe.model.db_query import DatabaseQuery

	if "offset" in inspect.signature(DatabaseQuery.execute).parameters:
		return
	execute = DatabaseQuery.execute

	@wraps(execute)
	def execute_with_offset(self, *args, offset=None, **kwargs):
		if offset is not None:
			kwargs["limit_start"] = offset
		return execute(self, *args, **kwargs)

	DatabaseQuery.execute = execute_with_offset


def _single_value_lock():
	"""`frappe.db.get_single_value(…, for_update=True)` is Frappe 16: a locking read of the Single, never cached."""
	import inspect

	from frappe.database.database import Database
	from frappe.utils import cast as cast_fieldtype

	original = Database.get_single_value
	if "for_update" in inspect.signature(original).parameters:
		return

	@wraps(original)
	def get_single_value(self, doctype, fieldname, cache=True, *, for_update=False, **kwargs):
		field = frappe.get_meta(doctype).get_field(fieldname) if for_update else None
		if not field:
			return original(self, doctype, fieldname, cache, **kwargs)
		rows = frappe.qb.get_query(
			table="Singles", filters={"doctype": doctype, "field": fieldname}, fields="value", for_update=True
		).run()
		return cast_fieldtype(field.fieldtype, rows[0][0] if rows else None)

	Database.get_single_value = get_single_value


def _list_terms():
	"""`get_list` taking query terms in `fields` and criteria in `filters` is Frappe 16: they are compiled and added after Frappe 15's checks.
	The subquery check still runs on the query without them: they come from our code, never from a request."""
	import inspect

	if not _lists_with_database_query():
		return

	from frappe.model.db_query import DatabaseQuery
	from frappe.query_builder.terms import NamedParameterWrapper
	from pypika.terms import Criterion, Field, Function, Star

	if not (hasattr(DatabaseQuery, "prepare_args") and hasattr(DatabaseQuery, "validate_generated_query")):
		return
	prepare_args = DatabaseQuery.prepare_args
	validate_generated_query = DatabaseQuery.validate_generated_query

	def get_function_term(field: dict):
		"""Frappe 16 asks for a function as `{"MIN": "file_name", "as": "first"}`: Frappe 15 only reads a string or a term."""
		functions = [key for key in field if key != "as"]
		if len(functions) != 1 or not isinstance(field[functions[0]], str):
			return field
		argument = field[functions[0]]
		term = Function(functions[0].upper(), Star() if argument == "*" else Field(argument))
		return term.as_(field["as"]) if field.get("as") else term

	def compile_sql(term, **options):
		wrapper = NamedParameterWrapper()
		sql = term.get_sql(quote_char="`", param_wrapper=wrapper, **options)
		for key, value in wrapper.get_parameters().items():
			sql = sql.replace(f"%({key})s", frappe.db.escape(value, percent=False))
		return sql

	@wraps(prepare_args)
	def prepare_args_with_terms(self):
		fields, filters = self.fields, self.filters
		if isinstance(fields, list | tuple) and any(isinstance(field, dict) for field in fields):
			fields = self.fields = [get_function_term(f) if isinstance(f, dict) else f for f in fields]
		terms = [field for field in fields or () if not isinstance(field, str) and field is not None]
		if isinstance(fields, str):
			terms = []
		criteria = (
			[item for item in filters if isinstance(item, Criterion)]
			if isinstance(filters, list | tuple)
			else []
		)
		if not terms and not criteria:
			return prepare_args(self)
		if terms:
			self.fields = [field for field in fields if isinstance(field, str) or field is None]
		if criteria:
			self.filters = [item for item in filters if not isinstance(item, Criterion)]
		args = prepare_args(self)
		args.fields_without_terms = args.fields
		compiled = [compile_sql(term, with_alias=True, subquery=True) for term in terms]
		args.fields = ", ".join([args.fields, *compiled] if args.fields else compiled)
		if criteria:
			conditions = [f"({args.conditions})"] if args.conditions else []
			# //// Neoffice — each criterion keeps its brackets: a top-level OR would swallow its neighbours.
			args.conditions = " and ".join(
				[*conditions, *(f"({compile_sql(criterion, subquery=True)})" for criterion in criteria)]
			)
		return args

	@wraps(validate_generated_query)
	def validate_generated_query_without_terms(self, args):
		if args.get("fields_without_terms") is not None:
			args = frappe._dict(args, fields=args.fields_without_terms)
		return validate_generated_query(self, args)

	DatabaseQuery.prepare_args = prepare_args_with_terms
	DatabaseQuery.validate_generated_query = validate_generated_query_without_terms


def _order_by_term_aliases():
	"""Frappe 16 lists with its own engine: it takes query terms in `fields` but refuses to order by their alias."""
	if _lists_with_database_query():
		return

	from frappe.database.query import Engine
	from pypika.terms import Term

	if not hasattr(Engine, "apply_fields") or getattr(Engine.apply_fields, "_commera_term_aliases", False):
		return
	apply_fields = Engine.apply_fields

	# //// Neoffice — the engine remembers the alias of a plain field or a function, never of a query term: ordering a
	# list by the alias of one (the Customers screen sorts by its spent and order counts) read as an unknown field.
	# Whatever else the engine is handed goes through (Frappe develop adds `cast_json_columns`).
	@wraps(apply_fields)
	def apply_fields_with_term_aliases(self, fields, *args, **kwargs):
		apply_fields(self, fields, *args, **kwargs)
		aliases = getattr(self, "field_aliases", None)
		if aliases is None:
			return
		aliases.update(
			field.alias
			for field in getattr(self, "fields", None) or ()
			if isinstance(field, Term) and field.alias
		)

	apply_fields_with_term_aliases._commera_term_aliases = True
	Engine.apply_fields = apply_fields_with_term_aliases


def parse_truncated_fiscal_year(doc, variable):
	"""`.TFY.` in a naming series (2026-2027 reads 26-27): ERPNext 16 resolves it, ERPNext 15 does not know it."""
	import inspect

	from erpnext.accounts import utils

	if "truncate" in inspect.signature(utils.get_fiscal_year).parameters:
		return utils.parse_naming_series_variable(doc, variable)
	return "-".join(part[-2:] for part in utils.parse_naming_series_variable(doc, "FY").split("-"))


def get_default_bank_cash_account(*args, fetch_balance=True, **kwargs):
	"""ERPNext 16 takes `fetch_balance=False` to skip the balance lookup; ERPNext 15 always does it, which is harmless."""
	import inspect

	from erpnext.accounts.doctype.journal_entry.journal_entry import get_default_bank_cash_account as original

	if "fetch_balance" in inspect.signature(original).parameters:
		kwargs["fetch_balance"] = fetch_balance
	return original(*args, **kwargs)


def get_preset_records(country=None):
	"""ERPNext 16 splits the records it seeds into `get_preset_records`; ERPNext 15 builds them inside `install`.

	On ERPNext 15, run `install` with its writes cut off: the one `make_records` call receives the list, which is kept."""
	import erpnext.setup.setup_wizard.operations.install_fixtures as fixtures

	if hasattr(fixtures, "get_preset_records"):
		return fixtures.get_preset_records(country)

	from erpnext.buying.doctype.supplier_scorecard import supplier_scorecard

	class Captured(Exception):
		pass

	records = []

	def capture(batch, *args, **kwargs):
		records.extend(batch)
		raise Captured

	real_make_records = fixtures.make_records
	real_scorecard_defaults = supplier_scorecard.make_default_records
	fixtures.make_records = capture
	supplier_scorecard.make_default_records = lambda *args, **kwargs: None
	try:
		fixtures.install(country)
	except Captured:
		pass
	finally:
		fixtures.make_records = real_make_records
		supplier_scorecard.make_default_records = real_scorecard_defaults
	return records


def _database_methods():
	from frappe.database.database import Database

	if hasattr(Database, "drop_columns"):
		return

	def drop_columns(self, doctype, columns):
		"""Drop columns from a doctype's table (`ALTER TABLE`), as Frappe 16 does."""
		drops = ", ".join(f"DROP `{column}`" for column in columns)
		self.sql_ddl(f"ALTER TABLE `tab{doctype}` {drops}")

	Database.drop_columns = drop_columns


def _currency_precision():
	import frappe.utils.data as data

	if hasattr(data, "get_currency_precision"):
		return

	def get_currency_precision():
		"""Return the configured Currency Precision, or None if it isn't set."""
		currency_precision = frappe.db.get_default("currency_precision")
		return frappe.utils.cint(currency_precision) if currency_precision not in (None, "") else None

	data.get_currency_precision = get_currency_precision


def _social_cards():
	"""Social cards need Chromium modules Frappe 15 lacks; stubs keep `commera.discovery.og` importable
	and drawing a card raises, which the callers treat as no card."""
	import frappe.utils.pdf as pdf

	if not hasattr(pdf, "get_host_url"):

		def get_host_url():
			return frappe.request.host_url if frappe.request else frappe.utils.get_url() + "/"

		pdf.get_host_url = get_host_url

	if not _has("frappe.utils.preview"):

		def safe_execute(fn):
			if fn:
				try:
					fn()
				except Exception:
					frappe.log_error("Preview cleanup failed")

		_install("frappe.utils.preview", safe_execute=safe_execute)

	if not _has("frappe.utils.pdf_generator.cdp_connection"):

		class CDPSocketClient:
			def __init__(self, *args, **kwargs):
				raise RuntimeError("Social cards need Frappe 16")

		package = types.ModuleType("frappe.utils.pdf_generator")
		package.__path__ = []
		sys.modules["frappe.utils.pdf_generator"] = package
		frappe.utils.pdf_generator = package
		_install("frappe.utils.pdf_generator.cdp_connection", CDPSocketClient=CDPSocketClient)


def _document_cache_key():
	import frappe.model.document as document

	if not hasattr(document, "get_document_cache_key"):
		document.get_document_cache_key = lambda doctype, name: f"document_cache::{doctype}::{name}"


def _in_test():
	"""Frappe 16 has `frappe.in_test`; Frappe 15 only `frappe.flags.in_test`. Commera and its payments library read it
	(the Stripe stub client depends on it), so it is a property that follows the flag until something sets it."""
	if hasattr(frappe, "in_test"):
		return

	class FrappeWithInTest(types.ModuleType):
		_in_test_override = None

		@property
		def in_test(self):
			if self._in_test_override is not None:
				return self._in_test_override
			try:
				return bool(frappe.flags.in_test)
			except Exception:
				return False

		@in_test.setter
		def in_test(self, value):
			# Frappe 15 code reads the flag, so setting `frappe.in_test` has to move it too.
			if self._in_test_override is None:
				self._flag_before = frappe.flags.in_test
			self._in_test_override = value
			frappe.flags.in_test = value

		@in_test.deleter
		def in_test(self):
			self._in_test_override = None
			frappe.flags.in_test = self._flag_before

	frappe.__class__ = FrappeWithInTest


def apply():
	_payments_core()
	_desk_app_pattern()
	_rate_limit()
	_whitelist_rate_limit()
	_cache_get_value()
	_cache_set_value()
	_sendmail_wrapper()
	_free_items()
	_query_or_filters()
	_query_ignore_permissions()
	_has_permission_print_logs()
	_list_terms()
	_order_by_term_aliases()
	_list_offset()
	_single_value_lock()
	_database_methods()
	_document_cache_key()
	_currency_precision()
	_social_cards()
	_in_test()
	_number_format_and_locale()
	_client_cache()
	_cloud_settings()
	_automation_engine()
	_redis_pickle_protocol()
	_http_cache()
	_get_controller()
	_extended_doctype_classes()
	_resolve_redirect()
	_value_cache_on_document_change()
	_meta_valid_fields()
	_transaction_control()
	_document_methods()
	_sqlite_search()
	_test_base_classes()
