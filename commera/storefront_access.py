import frappe
from frappe import _
from frappe.website.utils import build_response

from commera import neo_storefront_access  # //// Neoffice
from commera.builder_themes.pages import is_builder_theme_path
from commera.localization import StorefrontLanguages, get_request_path, strip_language_prefix
from commera.localization.routing import get_api_method, is_page_path
from commera.roles import has_app_permission

SETTINGS_DOCTYPE = "Commera Settings"


# First segments of the storefront pages after the language prefix; sitemap*, llms.txt and feeds list the catalogue.
STOREFRONT_SEGMENTS = frozenset(
	{
		"",
		"index",
		"index.md",
		"products",
		"products.md",
		"cart",
		"account",
		"b2b",
		"page",
		"track-order",
		"storefront-cart",
		"storefront-login",
		"og-image",
		"og_image_render",  # //// Neoffice — the files behind /og-image and /page answer at their own names too
		"shop_web_page",  # //// Neoffice — see above
		"llms.txt",
		"llms-full.txt",
		"feeds",
	}
)

# The guest APIs that serve the storefront. A private store answers them for staff only.
STOREFRONT_API_PREFIXES = (
	"commera.api.storefront.",
	"commera.api.cart.",
	"commera.api.search.",
	"commera.api.server_cart.",
	"commera.api.payments.",
	"commera.api.checkout.",
	"commera.api.shipping.",
	"commera.api.signup.",
	"commera.api.reviews.",
)
STOREFRONT_API_METHODS = frozenset(
	{"commera.api.utils.notify_user_product", "commera.api.utils.get_search_results"}
)
# Staff sign in to preview the store, and a shopper who paid before it closed sees the payment land.
OPEN_STOREFRONT_API_METHODS = frozenset(
	{
		"commera.api.storefront.auth.send_login_code",
		"commera.api.storefront.auth.log_in",
		"commera.api.storefront.auth.log_out",
		"commera.api.signup.send_login_otp",
		"commera.api.signup.verify_login_otp",
		"commera.api.payments.confirm_payment",
	}
)


def get_store_name() -> str:
	return (
		frappe.get_cached_doc(SETTINGS_DOCTYPE).store_name
		or frappe.get_cached_doc("Website Settings").app_name
		or ""
	)


def is_storefront_published() -> bool:
	from commera.storefront_cache import get_epoch_cached

	# //// Neoffice — closed too while the old shop's products wait: it would show an empty list
	if neo_storefront_access.takeover.is_awaited():
		return False
	return bool(
		get_epoch_cached(
			"storefront_published",
			(),
			("shop", "prices"),
			lambda: int(bool(frappe.get_cached_doc(SETTINGS_DOCTYPE).storefront_published)),
			ttl=60,
		)
	)


def is_storefront_hidden() -> bool:
	"""The storefront is closed to this user: not open yet, in maintenance, or for signed-in customers only."""
	return neo_storefront_access.get_closure() is not None  # //// Neoffice


def is_storefront_api(method: str) -> bool:
	if method in OPEN_STOREFRONT_API_METHODS:
		return False
	return method in STOREFRONT_API_METHODS or method.startswith(STOREFRONT_API_PREFIXES)


def block_private_storefront_api():
	"""auth_hooks hook: a private store's pages show "coming soon", so its storefront APIs refuse too.
	Runs after the API key check, so staff who preview the store with a key pass."""
	method = get_api_method()
	# //// Neoffice — is_storefront_hidden() also says maintenance and signed-in customers only here: neo_storefront_access
	# //// .guard_api_request answers for those, and keeps an order or a quote opened by its link
	closure = method and is_storefront_api(method) and neo_storefront_access.get_closure()
	if closure == "unpublished":
		frappe.throw(_("We're getting the store ready. Check back soon."), frappe.PermissionError)


def is_storefront_path(path: str) -> bool:
	"""A language-prefixed page path, a storefront page or a page of the active theme.
	The theme test takes the path as is: the renderer keeps the prefix of /ar/private/x too."""
	path = "/" + path.strip("/")
	language, rest = strip_language_prefix(path, include_unpublished=True)
	if language and is_page_path(rest):
		return True
	segment = path.strip("/").split("/", 1)[0]
	return segment in STOREFRONT_SEGMENTS or segment.startswith("sitemap") or has_theme_page(path)


# //// Neoffice — `language_code`: the page as a prefix asks for it (is_website_page). Upstream reads the default alone.
def has_theme_page(path: str, language_code: str | None = None) -> bool:
	"""A page of the active theme at `path` in the default language, which has no prefix."""
	from commera.shop_themes.theme_resolver import find_theme_page

	# //// Neoffice — see above
	language_code = language_code or StorefrontLanguages.load().default.code
	return find_theme_page(path.strip("/"), language_code) is not None


class PrivateStorefrontPage:
	def __init__(self, path, http_status_code=None):
		self.path = path

	def can_render(self):
		# //// Neoffice — upstream judges the address as it is typed: see get_asked_pages.
		closure = neo_storefront_access.get_closure()
		if closure is None:
			return False
		# //// Neoffice — a shop not taken over yet leaves the website's home and the sitemaps as they were.
		if closure == "unpublished" and neo_storefront_access.takeover.keeps(self.path):
			return False
		pages = neo_storefront_access.get_asked_pages(self.path)  # //// Neoffice
		# //// Neoffice — the pages of the old shop too. Not while this one is not open yet: the old one may still sell.
		if closure != "unpublished" and any(map(neo_storefront_access.is_old_shop_page, pages)):
			return True
		if not any(map(neo_storefront_access.is_shop_page, pages)) or (
			closure == "login" and neo_storefront_access.stays_open(pages)
		):
			return False
		# //// Neoffice — a website beside a closed shop keeps its sitemap (site_sitemap.py).
		return not (
			all(page.startswith("/sitemap") for page in pages) and neo_storefront_access.has_site_pages()
		)

	def render(self):
		return neo_storefront_access.render_closed_page(
			self.path, neo_storefront_access.get_closure()
		)  # //// Neoffice


# //// Neoffice — the pages of the shop typed with capitals (/PRODUCTS, /Products/x) were answered by the old shop's
# //// own pages, with prices, a cart and none of the gates: they go to the address the shop serves.
CASED_SEGMENTS = STOREFRONT_SEGMENTS - {"", "index"}
