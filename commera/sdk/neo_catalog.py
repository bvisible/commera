# //// Neoffice — added file (no upstream equivalent)
"""What our product pages add to upstream's read of a product (sdk/catalog.py)."""

from frappe.utils.html_utils import sanitize_html

# The parts of webshop_catalog/content.py the page prints as HTML, each with the key that holds it.
HTML_PARTS = {"specifications": "value", "tabs": "content", "offers": "content"}


def clean_html(html: str | None) -> str | None:
	"""As upstream cleans the description: a text written straight to the database met no check when it was saved."""
	return sanitize_html(html, always_sanitize=True)


def clean_content(content: dict) -> dict:
	"""The specifications, tabs and offers of a product, their formatting kept, without scripts or event handlers."""
	for part, key in HTML_PARTS.items():
		for row in content.get(part) or []:
			row[key] = clean_html(row[key])
	return content
