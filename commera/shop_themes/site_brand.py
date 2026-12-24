# //// Neoffice — added file (no upstream equivalent)
"""The shop wears the brand chosen in the Builder's Appearance screen: its header prints it as CSS variables on every page,
this file gives them the names the shop's theme reads. A site that chose nothing keeps the look of the theme."""

import frappe
from frappe.utils.caching import request_cache
from markupsafe import Markup

# What Appearance changes; a value that is still the field's own default was chosen by nobody.
BRAND_FIELDS = ("primary_color", "secondary_color", "text_color", "heading_font", "body_font", "radius_style")

# Variables and not values: a page without the Builder's header has none of them and falls back on the theme's look.
CSS = """:root{
--theme-font:var(--body-font);
--theme-heading-font:var(--heading-font);
--theme-brand-color:var(--btn-primary);
--theme-brand-text-color:var(--btn-primary-text);
}
html[data-corners]{--corner-scale:%s}
.button-primary:not(:disabled):hover{background-color:var(--btn-primary-hover)}"""

# The theme draws a button at 8px times this scale: the corner a button of the site has.
CORNERS = {"Sharp": 0, "Subtle": 0.5, "Rounded": 1.5, "Soft": 2.5}


@request_cache
def get_site_config():
	"""The Builder's brand for this site (each site of a multi-shop has its own), None when nothing was chosen."""
	if "builder" not in frappe.get_installed_apps():
		return None
	from builder.hf_utils.header_footer import get_header_footer_config

	config = get_header_footer_config()
	return config if config and is_chosen(config) else None


def is_chosen(config) -> bool:
	if config.get("token_prefix"):
		return True
	defaults = {field: config.meta.get_field(field) for field in BRAND_FIELDS}
	return any(
		config.get(field) and str(config.get(field)).lower() != str(docfield.default or "").lower()
		for field, docfield in defaults.items()
		if docfield
	)


def get_css() -> Markup | None:
	"""The site's brand for the head of a page of the shop, None when the theme keeps its own look."""
	config = get_site_config()
	if not config:
		return None
	css = CSS % CORNERS.get(config.get("radius_style"), CORNERS["Subtle"])
	return Markup(f'<style id="site-brand">{css}</style>')  # nosemgrep: security.frappe-markup


def get_font_links(settings) -> Markup:
	"""The fonts a shop chose in its theme before the brand moved to the Builder, from the site's own copy: a link to
	Google would hand it every visitor's address."""
	fonts = [font for font in (settings.get("heading_font"), settings.get("font")) if font]
	if not fonts or "builder" not in frappe.get_installed_apps():
		return Markup("")
	from builder.hosted_fonts import chrome_stylesheets

	sheets = chrome_stylesheets({"heading_font": fonts[0], "body_font": fonts[-1]})
	return Markup("").join(Markup('<link rel="stylesheet" href="{}">').format(sheet) for sheet in sheets)


def get_logo() -> str:
	"""The logo of the site's header, "" when it shows a name or, for want of a logo, Neoffice's own mark."""
	if "builder" not in frappe.get_installed_apps():
		return ""
	from builder.hf_utils.header_footer import get_header_footer_config

	config = get_header_footer_config()
	logo = config.get_logo_data() if config else {}
	image = logo.get("image") if logo.get("type") == "Image" else ""
	return "" if not image or image.startswith("/assets/neoffice_theme/") else image
