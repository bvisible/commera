# //// Neoffice — added file (no upstream equivalent)
"""Frappe 15 compatibility layer for Commera, which targets Frappe 16.

Applied once, at the import of the `commera` package, before any other Commera module loads. Each name is added only when
Frappe lacks it, so on Frappe 16 this module does nothing. To remove when the fleet runs Frappe 16."""

import re
import sys
import types
from dataclasses import dataclass
from functools import wraps

import frappe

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
	if hasattr(frappe, "client_cache"):
		return

	class ClientCache:
		def get_doc(self, doctype, name=None):
			return frappe.get_cached_doc(doctype, name)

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
		)


def _http_cache():
	import frappe.utils.caching as caching

	if hasattr(caching, "http_cache"):
		return

	def http_cache(*, public: bool = False, max_age: int | None = None, stale_while_revalidate: int | None = None):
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
				if headers is not None and frappe.request and frappe.request.method == "GET" and qualified_name in frappe.request.path:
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


def _test_base_classes():
	# //// Neoffice — Frappe 16 names its test base classes IntegrationTestCase / UnitTestCase and gives them `patch_hooks`
	# and `change_settings`; Frappe 15 only has FrappeTestCase, with those two as plain functions.
	import frappe.tests as frappe_tests
	from frappe.tests.utils import FrappeTestCase
	from frappe.tests.utils import change_settings as change_settings_function
	from frappe.tests.utils import patch_hooks as patch_hooks_function

	class IntegrationTestCase(FrappeTestCase):
		patch_hooks = staticmethod(patch_hooks_function)
		change_settings = staticmethod(change_settings_function)

	for name in ("IntegrationTestCase", "UnitTestCase"):
		if not hasattr(frappe_tests, name):
			setattr(frappe_tests, name, IntegrationTestCase)


def _rate_limit():
	"""Frappe 16 added `user_based` and `endpoint` to `rate_limit`; port its counter logic for the calls that use them."""
	import inspect

	import frappe.rate_limiter as rate_limiter

	original = rate_limiter.rate_limit
	if "user_based" in inspect.signature(original).parameters:
		return

	def rate_limit(
		key=None, limit=5, seconds=24 * 60 * 60, methods="ALL", ip_based=True, endpoint=None, user_based=False
	):
		if endpoint is None and not user_based:
			return original(key, limit, seconds, methods, ip_based)

		def decorator(fn):
			counter = endpoint or f"{fn.__module__}.{fn.__qualname__}"

			@wraps(fn)
			def wrapper(*args, **kwargs):
				if not frappe.request or (
					methods != "ALL" and frappe.request.method and frappe.request.method.upper() not in methods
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
				frappe.cache.set(cache_key, 0, ex=seconds, nx=True)  # nosemgrep: frappe-cache-breaks-multitenancy
				value = frappe.cache.incrby(cache_key, 1)
				if value > _limit:
					# Frappe 15 has no frappe.local.response_headers: the Retry-After header is then left out.
					headers = getattr(frappe.local, "response_headers", None)
					if headers is not None:
						headers["Retry-After"] = str(max(frappe.cache.ttl(cache_key), 1))
					frappe.throw(
						frappe._("You hit the rate limit because of too many requests. Please try after sometime."),
						frappe.RateLimitExceededError,
					)
				return fn(*args, **kwargs)

			return wrapper

		return decorator

	rate_limiter.rate_limit = rate_limit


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


def _sendmail_wrapper():
	"""`frappe.sendmail(wrapper=…)`, the HTML template around an email body, is Frappe 16: Frappe 15 hardcodes the standard one.

	Frappe 15 renders the body while `sendmail` runs (the queue builder), so a context variable read by
	`frappe.get_template` carries the choice for the duration of the call."""
	import contextvars
	import inspect

	original = frappe.sendmail
	if "wrapper" in inspect.signature(original).parameters:
		return
	chosen = contextvars.ContextVar("commera_email_wrapper", default=None)
	standard = "templates/emails/standard.html"
	get_template = frappe.get_template

	@wraps(get_template)
	def get_template_with_wrapper(path, *args, **kwargs):
		override = chosen.get()
		return get_template(override if override and path == standard else path, *args, **kwargs)

	@wraps(original)
	def sendmail(*args, wrapper=None, **kwargs):
		token = chosen.set(wrapper)
		try:
			return original(*args, **kwargs)
		finally:
			chosen.reset(token)

	frappe.get_template = get_template_with_wrapper
	frappe.sendmail = sendmail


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
	"""Social cards are drawn by Chromium through modules Frappe 15 does not have.

	The stubs keep `commera.og` importable (Frappe imports every www/ page, one of them loads it): drawing a card
	raises, and the callers already treat that as "no card"."""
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
	# Frappe 16 exposes `frappe.in_test`; the test code of Commera patches it.
	if not hasattr(frappe, "in_test"):
		frappe.in_test = False


def apply():
	_desk_app_pattern()
	_rate_limit()
	_cache_get_value()
	_sendmail_wrapper()
	_database_methods()
	_document_cache_key()
	_currency_precision()
	_social_cards()
	_in_test()
	_number_format_and_locale()
	_client_cache()
	_cloud_settings()
	_http_cache()
	_get_controller()
	_document_methods()
	_sqlite_search()
	_test_base_classes()
