# //// Neoffice — added file (no upstream equivalent)
"""The product listing's blocks, whose filters follow the shop's filters setting: the column, the pills and the drawers.
What this file does not say is upstream's (recipe_markup.py), recipes.py reads it here."""

from commera.builder_themes import recipe_markup
from commera.builder_themes.recipe_markup import (
	COLLECTION_LINKS,
	LISTING_HEADER,
	NO_RESULTS,
	PAGINATION,
	SORT,
	nest,
	product_grid,
)

STYLES = {
	# The pill a filter group or the filters drawer opens from (details > summary, no script).
	"%disclosure%": "{display:inline-flex;align-items:center;gap:6px;padding:8px 16px;border:1px solid %line%;"
	"border-radius:999px;font-size:14px;list-style:none;cursor:pointer} :hover{border-color:currentColor}",
}


def __getattr__(name: str):
	return getattr(recipe_markup, name)


def fill(markup: str) -> str:
	"""Upstream's `fill`, with our styles put in first: they hold some of upstream's."""
	for name, value in STYLES.items():
		markup = markup.replace(name, value)
	return recipe_markup.fill(markup)


# The applied filters and the filter groups are blocks of their own, which the column, the pills and the drawers below
# all reuse.
APPLIED_FILTERS = """
div if(commera.has_active_filters) {display:flex;flex-direction:column;gap:10px} // Applied filters
  div repeat(commera.active_filters) {display:flex;flex-wrap:wrap;gap:8px}
    a bind(href=url) %pill%
      span bind(text=label)
      span [aria-hidden=true] "✕"
  a bind(href=commera.clear_filters_url) "Clear all" {font-size:14px;text-decoration:underline;color:inherit}
"""

FILTER_GROUPS = """
div repeat(commera.filters) {display:flex;flex-direction:column;gap:28px} // Filter groups
  div {display:flex;flex-direction:column;gap:10px}
    p bind(text=name) {margin:0;font-weight:600}
    div repeat(values) {display:flex;flex-direction:column;gap:8px}
      a bind(href=url data-commera-active=is_active) {display:flex;justify-content:space-between;gap:12px;font-size:14px;%link%} :hover{opacity:.7}
        span bind(text=label)
        span bind(text=count) {%muted%}
"""

FILTERS = f"""
aside [aria-label=Filters] {{display:flex;flex-direction:column;gap:28px}} // Filters
{nest(APPLIED_FILTERS, 1)}
{nest(FILTER_GROUPS, 1)}
"""

# Each part shows by a flag of `commera.layout`, the shop's filters setting (webshop_catalog/filter_layout.py), so the
# setting moves the filters without touching the blocks.
FILTERS_ON_TOP = """
div if(commera.layout.top) {display:flex;flex-wrap:wrap;gap:8px} // Filters on top
  div repeat(commera.filters) {display:flex;flex-wrap:wrap;gap:8px}
    details {position:relative} // Filter
      summary bind(text=name) %disclosure%
      div repeat(values) {position:absolute;top:calc(100% + 8px);left:0;z-index:20;min-width:220px;max-height:320px;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px;background-color:Canvas;color:CanvasText;border:1px solid %line%;border-radius:12px}
        a bind(href=url data-commera-active=is_active) {display:flex;justify-content:space-between;gap:12px;font-size:14px;%link%} :hover{opacity:.7}
          span bind(text=label)
          span bind(text=count) {%muted%}
"""


def filters_drawer(flag: str, style: str) -> str:
	"""The filters behind a "Filters" button that opens in the page (details, no script)."""
	return f"""
details if(commera.layout.{flag}) {style} // Filters drawer
  summary "Filters" %disclosure%
  div {{display:flex;flex-direction:column;padding-top:20px}}
{nest(FILTER_GROUPS, 2)}
"""


FILTERS_COLUMN = f"""
aside [aria-label=Filters] if(commera.layout.side) {{width:240px;margin-right:48px}} m{{display:none}} // Filters column
{nest(FILTER_GROUPS, 1)}
"""

# The body of the listing follows the filters layout.
LISTING_BODY = f"""
  div {{display:grid;grid-template-columns:auto minmax(0, 1fr);align-items:start}} m{{grid-template-columns:1fr}} // Listing body
{nest(FILTERS_COLUMN, 2)}
    div {{display:flex;flex-direction:column;gap:24px;grid-column:2;min-width:0}} m{{grid-column:1}}
{nest(FILTERS_ON_TOP, 3)}
{nest(filters_drawer("phone_drawer", "{display:none} m{display:block}"), 3)}
{nest(filters_drawer("drawer", "{display:block}"), 3)}
{nest(APPLIED_FILTERS, 3)}
{nest(SORT, 3)}
{nest(NO_RESULTS, 3)}
{nest(product_grid("commera.products"), 3)}
{nest(PAGINATION, 3)}
"""

LISTING = f"""
section %section% // Product listing
{nest(LISTING_HEADER, 1)}
{nest(COLLECTION_LINKS, 1)}
{nest(LISTING_BODY, 0)}
"""
