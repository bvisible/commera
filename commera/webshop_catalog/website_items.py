# //// Neoffice — added file (no upstream equivalent)
"""Every product of the store has its Website Item, as in the ERP (the cart refuses an item without one), and the
publish switch and the `published` flag are one thing, whichever side is ticked."""

import frappe
from frappe import _
from frappe.core.doctype.file.utils import extract_images_from_html
from frappe.utils import cint, create_batch, cstr, now

from commera import doctype_owner, old_addresses
from commera.catalog.media import can_be_reduced
from commera.utils import IN_CLAUSE_CHUNK_SIZE
from commera.webshop_catalog import slug
from commera.webshop_catalog.put_online import COPIED_FIELDS, make_website_item

# The imports of the publish rules are inside the functions: the admin API, which creates the products, imports this
# module, and those rules import the admin API.
PAGE = "Style Attribute Variant"
SLIDESHOW = "Website Slideshow"
FOCUS_FIELD = "custom_image_focus"
# What a Website Item can say about its product on its own. An empty one, as made here, replaces nothing.
OWN_CONTENT_FIELDS = (
	"website_image",
	"slideshow",
	"short_description",
	"web_long_description",
	"website_content",
	"neoffice_video_url",
	"seo_title",
	"seo_description",
)
OWN_CONTENT_TABLES = ("videos", "tabs", "offers", "website_specifications")


def has_website_items() -> bool:
	"""Whether a Website Item can be loaded here: the type is there and an app owns it (the webshop, then Commera)."""
	return doctype_owner.is_doctype_loadable("Website Item")


def is_made_meanwhile(product: str, error: Exception) -> bool:
	"""Whether an import failed because another run made the product since its list was read: a Website Item saved during
	an import queues its product (follow.py). The database refuses the second one, and this transaction may not see the
	first. One it does see and which sells another item is a renamed item's, under the name it had: a real failure."""
	from commera.webshop_catalog import lots

	lots.hold_the_product(error)
	if not isinstance(error, frappe.DuplicateEntryError) or error.args[:1] != (
		"Style Attribute Configurator",
	):
		return False
	return frappe.db.get_value("Style Attribute Configurator", error.args[1], "item_template") in (
		None,
		product,
	)


def ensure_website_items(product: str) -> list:
	"""A Website Item for the product and each variant that has none, online only where a published page sells it."""
	# An app that owns the type is enough, whichever it is: its table alone may outlive it.
	if not has_website_items():
		return []
	codes = [product, *frappe.get_all("Item", filters={"variant_of": product}, pluck="name", order_by="name")]
	have = set()
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		have.update(frappe.get_all("Website Item", filters={"item_code": ["in", chunk]}, pluck="item_code"))
	return make_website_items(product, [code for code in codes if code not in have])


def make_website_items(product: str, missing: list) -> list:
	"""The Website Items of these items of the product, which have none; the names made. See ensure_website_items."""
	if not missing or not has_website_items():
		return []
	sources = frappe.get_all("Item", filters={"name": ["in", missing]}, fields=[*COPIED_FIELDS, "image"])
	made = []
	online = get_online_codes(product, missing)
	for source in sources:
		website_item = make_website_item(source, save=False)
		# The field defaults to 1: the product is a draft until the seller publishes it.
		website_item.published = 0
		# Who may create the Item may give it its Website Item; a shop role need not hold rights on the latter.
		website_item.insert(ignore_permissions=True)
		made.append(website_item.name)
		if source.item_code in online:
			frappe.db.set_value("Website Item", website_item.name, "published", 1)
	return made


def get_online_codes(product: str, item_codes: list) -> set:
	"""Which of these items of the product a published page sells; the product itself when any page is online."""
	pages = frappe.get_all(PAGE, filters={"item_style": product, "is_published": 1}, pluck="name")
	if not pages:
		return set()
	listed = frappe.get_all(
		"Color Size Item", filters={"parent": ["in", pages], "parenttype": PAGE}, pluck="item_code"
	)
	return (set(listed) | {product}) & set(item_codes)


def put_back_on_sale(product: str, item_codes: list) -> None:
	"""Tick the Website Items of variants the product sells again."""
	if not item_codes or not has_website_items():
		return
	for chunk in create_batch(list(get_online_codes(product, item_codes)), IN_CLAUSE_CHUNK_SIZE):
		frappe.db.set_value("Website Item", {"item_code": ["in", chunk]}, "published", 1)


def get_variants_off_sale(item_codes: list) -> set:
	"""The sizes the store must not offer: disabled in the ERP, or a variant unticked while its product is online."""
	disabled, products = set(), {}
	for chunk in create_batch([code for code in item_codes if code], IN_CLAUSE_CHUNK_SIZE):
		for item in frappe.get_all(
			"Item", filters={"name": ["in", chunk]}, fields=["name", "disabled", "variant_of"]
		):
			if item.disabled:
				disabled.add(item.name)
			elif item.variant_of:
				products[item.name] = item.variant_of
	if not products or not has_website_items():
		return disabled
	ticks = {}
	for chunk in create_batch(list(set(products) | set(products.values())), IN_CLAUSE_CHUNK_SIZE):
		filters = {"item_code": ["in", chunk]}
		ticks.update(
			frappe.get_all("Website Item", filters=filters, fields=["item_code", "published"], as_list=True)
		)
	return disabled | {
		code for code, product in products.items() if ticks.get(code) == 0 and ticks.get(product)
	}


def get_unsold_in_the_former_shop(item_codes: list) -> set:
	"""Those a Website Item of their own says offline, or their product's when they have none. An item with neither is a line a
	seller wrote."""
	products = dict(
		frappe.get_all(
			"Item", filters={"name": ["in", item_codes]}, fields=["name", "variant_of"], as_list=True
		)
	)
	family = [code for code in {*products, *products.values()} if code]
	fields = ["item_code", "published"]
	ticks = dict(
		frappe.get_all("Website Item", filters={"item_code": ["in", family]}, fields=fields, as_list=True)
	)
	return {code for code, product in products.items() if ticks.get(code, ticks.get(product)) == 0}


def leave_out_off_sale(sizes_by_page: dict[str, list]) -> dict[str, list]:
	"""{page: its sizes}, without those the store must not offer."""
	off = get_variants_off_sale([size["item_code"] for sizes in sizes_by_page.values() for size in sizes])
	return {
		page: [size for size in sizes if size["item_code"] not in off]
		for page, sizes in sizes_by_page.items()
	}


def keep_store_address(website_item, method=None) -> None:
	"""A form opened before the page gave its address holds the former one: saving it would make the two
	addresses redirect to each other."""
	keep_page_address(website_item)
	refuse_a_taken_address(website_item)


def keep_page_address(website_item) -> None:
	before = website_item.get_doc_before_save()
	kept = cstr(before.route).strip("/") if before else ""
	prefix = old_addresses.PRODUCT_PREFIX
	if not kept.startswith(prefix) or cstr(website_item.route).strip("/").startswith(prefix):
		return
	product = get_product_code(website_item.item_code)
	if frappe.db.exists(PAGE, {"route": kept.removeprefix(prefix), "item_style": product}):
		website_item.route = before.route


def refuse_a_taken_address(website_item) -> None:
	"""The old shop sends the former address to the new one: were another page there, this one would lead to it."""
	page = get_moved_page(website_item)
	if not page:
		return
	filters = {"route": page.address, "name": ["!=", page.name]}
	if taken := frappe.db.get_value(PAGE, filters, "display_name"):
		frappe.throw(_("{0} already has this address. Choose another one.").format(taken))


def get_moved_page(website_item) -> dict | None:
	"""The page at the address this Website Item is leaving, with both addresses; None when it leaves none."""
	before = website_item.get_doc_before_save()
	former, route = slug.get_address(before or {}), slug.get_address(website_item)
	if not former or not route or former == route:
		return None
	filters = {"item_style": get_product_code(website_item.item_code), "route": former}
	page = frappe.db.get_value(PAGE, filters, ["name", "item_style", "is_published"], as_dict=True)
	return page and frappe._dict(page, former=former, address=route)


def move_page(website_item) -> None:
	"""A new address on a Website Item moves the page that was at the former one, and no other of its product."""
	page = get_moved_page(website_item)
	if not page or not slug.is_free(page.address, page.name):
		return
	frappe.db.set_value(PAGE, page.name, "route", page.address)
	# Another Website Item of the product may say the same address (the model's): left there, it would send a page back.
	write_held_route(page.item_style, page.former, page.address)
	if page.is_published:
		prefix = old_addresses.PRODUCT_PREFIX
		old_addresses.remember(prefix + page.former, f"/{prefix}{page.address}")


def get_product_code(item_code: str) -> str:
	"""The product an item belongs to: the template of a variant, else the item itself."""
	return frappe.db.get_value("Item", item_code, "variant_of") or item_code


def sync_published(page_names: list) -> None:
	"""Tick or untick the Website Items behind these pages, as the pages are now: the product's own is online while
	any page is, a variant's while its page is. Written without a save, so the shop does not rebuild for it."""
	if not page_names or not has_website_items():
		return
	products = set(
		frappe.get_all(PAGE, filters={"name": ["in", page_names]}, pluck="item_style", distinct=True)
	)
	for product in filter(None, products):
		pages = dict(
			frappe.get_all(
				PAGE, filters={"item_style": product}, fields=["name", "is_published"], as_list=True
			)
		)
		online = {product: any(pages.values())}
		rows = frappe.get_all(
			"Color Size Item",
			filters={"parent": ["in", list(pages)], "parenttype": PAGE},
			fields=["parent", "item_code"],
		)
		# Only the variants of the pages named move: one unticked on another page stays so.
		moved = {row.item_code for row in rows if row.parent in page_names}
		for row in rows:
			if row.item_code in moved and row.item_code != product:
				online[row.item_code] = online.get(row.item_code) or bool(pages[row.parent])
		for website_item in frappe.get_all(
			"Website Item",
			filters={"item_code": ["in", list(online)]},
			fields=["name", "item_code", "published"],
		):
			wanted = cint(online[website_item.item_code])
			if website_item.published != wanted:
				frappe.db.set_value("Website Item", website_item.name, "published", wanted)


def take_offline(item_codes: list) -> None:
	"""Untick the Website Items of variants the product no longer sells."""
	if not item_codes or not has_website_items():
		return
	for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		frappe.db.set_value("Website Item", {"item_code": ["in", chunk]}, "published", 0)


def on_page_update(doc, method=None) -> None:
	"""A page saved online or taken off, from the store's screens or the ERP form."""
	before = doc.get_doc_before_save()
	was_published = cint(before.is_published) if before else 0
	if cint(doc.is_published) != was_published:
		sync_published([doc.name])
	if before and get_photos(before) != get_photos(doc):
		write_photos(doc)
	if before and cstr(before.get(FOCUS_FIELD)) != cstr(doc.get(FOCUS_FIELD)):
		write_focus(doc.item_style)


def apply_publication(website_item) -> None:
	"""The `published` flag changed on a Website Item: the pages of its product follow it, under the rules of the
	publish button. A product that may not go online is unticked again, and the person is told why."""
	before = website_item.get_doc_before_save()
	published = cint(website_item.published)
	if published == (cint(before.published) if before else 0):
		return

	product = get_product_code(website_item.item_code)
	pages = frappe.get_all(PAGE, filters={"item_style": product}, pluck="name")
	if not pages:
		return
	if website_item.item_code != product:
		refresh_pages(get_pages_selling(pages, website_item.item_code, keep_if_another_is_online=False))
		pages = get_pages_selling(pages, website_item.item_code, keep_if_another_is_online=not published)
	elif published:
		# The page of a colour taken off sale holds no size: the product put back online leaves it offline.
		pages = get_pages_with_sizes(pages) or pages
	if not pages:
		return

	from commera.api.admin.catalog import get_publish_blockers
	from commera.commera_ecommerce.doctype.bulk_publish_variants.bulk_publish_variants import publish_variants

	changed = publish_variants(published, names=pages)
	blocked = {}
	if published:
		blocked = {name: reasons for name, reasons in get_publish_blockers(pages).items() if reasons}
		if len(blocked) == len(pages):
			website_item.db_set("published", 0)
		if blocked:
			frappe.msgprint(
				_("The store keeps this product offline: {0}").format(
					", ".join(sorted({reason for reasons in blocked.values() for reason in reasons}))
				),
				title=_("Not published"),
				indicator="orange",
			)
	kept_offline = []
	if blocked:
		filters = {"name": ["in", list(blocked)], "is_published": 0}
		kept_offline = frappe.get_all(PAGE, filters=filters, pluck="name")
	sync_published([*changed, *kept_offline])


def get_pages_with_sizes(pages: list) -> list:
	filters = {"parent": ["in", pages], "parenttype": PAGE}
	return frappe.get_all("Color Size Item", filters=filters, pluck="parent", distinct=True) if pages else []


def get_off_sale(pages: list) -> set:
	"""The pages of a colour taken off sale: made by the takeover and left without a size. Nothing to complete there."""
	empty = set(pages) - set(get_pages_with_sizes(pages))
	if not empty:
		return empty
	from commera.webshop_catalog.migration import get_journal

	return empty.intersection((get_journal() or {}).get("products", {}).get("created", {}).get(PAGE, []))


def refresh_pages(pages: list) -> None:
	"""A size left or came back: the cached pages and the search follow."""
	if not pages:
		return
	from commera.search.sync import enqueue_upsert_many
	from commera.storefront_cache import bump_catalog

	enqueue_upsert_many(PAGE, pages)
	bump_catalog()


def get_pages_selling(pages: list, item_code: str, keep_if_another_is_online: bool) -> list:
	"""The pages that sell this variant; when it goes off, a page stays while another of its variants is online."""
	selling = frappe.get_all(
		"Color Size Item",
		filters={"parent": ["in", pages], "parenttype": PAGE, "item_code": item_code},
		pluck="parent",
	)
	if not keep_if_another_is_online or not selling:
		return selling
	others = frappe.get_all(
		"Color Size Item",
		filters={"parent": ["in", selling], "parenttype": PAGE, "item_code": ["!=", item_code]},
		fields=["parent", "item_code"],
	)
	online = (
		set(
			frappe.get_all(
				"Website Item",
				filters={"item_code": ["in", [row.item_code for row in others]], "published": 1},
				pluck="item_code",
			)
		)
		if others
		else set()
	)
	kept = {row.parent for row in others if row.item_code in online}
	return [page for page in selling if page not in kept]


def has_own_content(name: str) -> bool:
	"""Whether this Website Item says something that replaces what is set on the store's screens."""
	return bool(get_with_own_content([name]))


def get_with_own_content(names: list) -> list:
	"""The ones among these that say something of their own, in the same order, read in a few queries."""
	if not names:
		return []
	meta = frappe.get_meta("Website Item")
	fields = [field for field in OWN_CONTENT_FIELDS if meta.has_field(field)]
	rows = {
		row.name: row
		for row in frappe.get_all(
			"Website Item",
			filters={"name": ["in", names]},
			fields=["name", "item_code", "description", *fields],
		)
	}
	with_tables = set()
	for table in OWN_CONTENT_TABLES:
		if field := meta.get_field(table):
			filters = {"parent": ["in", names], "parenttype": "Website Item", "parentfield": table}
			with_tables.update(frappe.get_all(field.options, filters=filters, pluck="parent"))
	codes = [row.item_code for row in rows.values()]
	of_items = dict(
		frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "description"], as_list=True)
	)

	def says_something(row):
		if row.name in with_tables or any(row.get(field) for field in fields):
			return True
		return bool(row.description) and row.description != of_items.get(row.item_code)

	return [name for name in names if name in rows and says_something(rows[name])]


def copy_to_website_item(item_code: str, before: dict, after: dict) -> None:
	"""A title, description or category changed on the item reaches the fields of its Website Item that were still
	the item's own copy; what someone wrote on the Website Item stays."""
	if not has_website_items():
		return
	name = frappe.db.get_value("Website Item", {"item_code": item_code})
	if not name:
		return
	website_item = frappe.db.get_value(
		"Website Item", name, ["web_item_name", "item_name", "description", "item_group"], as_dict=True
	)
	values = {}
	for target, source in (
		("web_item_name", "item_name"),
		("item_name", "item_name"),
		("description", "description"),
		("item_group", "item_group"),
	):
		if before[source] != after[source] and website_item[target] == before[source]:
			values[target] = after[source]
	if values:
		frappe.db.set_value("Website Item", name, values)


def write_title(product: str, title: str) -> None:
	"""A title set on the product replaces the one its Website Item gave the pages; one written on a page itself stays."""
	names = get_followed_names(product, get_family(product))
	if not names:
		return
	former = frappe.get_all("Website Item", filters={"name": ["in", names]}, pluck="web_item_name")
	write_content(product, {"web_item_name": title})
	filters = {"item_style": product, "display_name": ["in", former]}
	if pages := frappe.get_all(PAGE, filters=filters, pluck="name"):
		frappe.db.set_value(PAGE, {"name": ["in", pages]}, "display_name", title)
		refresh_pages(pages)


def write_route(product: str, former: str, route: str) -> None:
	"""The Website Items at the page's former address take the new one: the follow would put the former back. When none is
	there, the first one it follows takes it, and the address that one had leads to the page."""
	if write_held_route(product, former, route):
		return
	prefix = old_addresses.PRODUCT_PREFIX
	for name in get_followed_names(product, get_family(product))[:1]:
		if held := frappe.db.get_value("Website Item", name, "route"):
			old_addresses.remember(held, f"/{prefix}{route}")
		frappe.db.set_value("Website Item", name, "route", prefix + route)
		frappe.clear_document_cache("Website Item", name)


def write_held_route(product: str, former: str, route: str) -> list[str]:
	"""The Website Items of the product at this address take the new one; returns them."""
	if not (names := [row.name for row in get_family(product)]):
		return []
	rows = frappe.get_all("Website Item", filters={"name": ["in", names]}, fields=["name", "route"])
	held = [row.name for row in rows if slug.get_address(row) == former]
	for name in held:
		frappe.db.set_value("Website Item", name, "route", old_addresses.PRODUCT_PREFIX + route)
		frappe.clear_document_cache("Website Item", name)
	return held


def get_photos(page) -> list[dict]:
	return [{"image": row.image, "image_alt": cstr(row.get("image_alt"))} for row in page.images if row.image]


def write_photos(page) -> None:
	"""The Website Items the page takes its photos from show exactly its own, in its order: the follow would put the
	former ones back (migration.add_images)."""
	names = get_photographed_names(page.item_style).get(page.name)
	if not names:
		return
	photos = get_photos(page)
	cover = photos[0] if photos else {}
	values = {
		"website_image": cover.get("image"),
		"website_image_alt": cstr(cover.get("image_alt"))[:140],
		"slideshow": write_slideshow(page.name, photos[1:]),
		# The webshop draws a small copy at the next save, and refuses the save when it cannot: such a cover is its own.
		"thumbnail": cover["image"] if cover and not can_be_reduced(cover["image"]) else None,
	}
	write_values(names, values)


def write_focus(product: str) -> None:
	"""The point a crop keeps is each page's own; the product's Website Item speaks for every page, so it says none as
	soon as there are several (migration.get_focus)."""
	names_by_page = get_photographed_names(product)
	named = set()
	for page, focus in frappe.get_all(
		PAGE, filters={"item_style": product}, fields=["name", FOCUS_FIELD], as_list=True
	):
		names = names_by_page.get(page, [])
		named.update(names)
		write_values(names, {"image_focus": focus or "Center"})
	write_values([row.name for row in get_family(product) if row.name not in named], {"image_focus": ""})


def get_photographed_names(product: str) -> dict[str, list]:
	"""{page: the Website Items its photos follow}: those of the items it sells, and the product's own when it is alone."""
	family = get_family(product)
	pages = frappe.get_all(PAGE, filters={"item_style": product}, pluck="name")
	if not family or not pages:
		return {}
	sold = {page: set() for page in pages}
	for page, item_code in frappe.get_all(
		"Color Size Item",
		filters={"parent": ["in", pages], "parenttype": PAGE},
		fields=["parent", "item_code"],
		as_list=True,
	):
		sold[page].add(item_code)
	if len(pages) == 1:
		sold[pages[0]].add(product)
	return {page: [row.name for row in family if row.item_code in codes] for page, codes in sold.items()}


def write_slideshow(page: str, photos: list) -> str | None:
	"""The photos after the cover, in a slideshow named after the page: one chosen in the ERP may serve elsewhere."""
	if not photos:
		return None
	if frappe.db.exists(SLIDESHOW, page):
		slideshow = frappe.get_doc(SLIDESHOW, page)
	else:
		slideshow = frappe.new_doc(SLIDESHOW)
		slideshow.slideshow_name = page
	slideshow.set("slideshow_items", photos)
	# Whoever may write the page may write its copy: the caller has checked the page.
	slideshow.save(ignore_permissions=True)
	return slideshow.name


def write_values(names: list, values: dict) -> None:
	"""Written straight: a save would queue the very rebuild this makes useless."""
	meta = frappe.get_meta("Website Item")
	values = clean("Website Item", {field: value for field, value in values.items() if meta.has_field(field)})
	if not names or not values:
		return
	frappe.db.set_value("Website Item", {"name": ["in", names]}, values)
	for name in names:
		frappe.clear_document_cache("Website Item", name)


def write_content(
	product: str, values: dict, tables: dict | None = None, for_all: dict | None = None
) -> None:
	"""What the page says is written on the Website Items too, or the follow puts their former words back. An emptied
	value is emptied on the whole family: its variants fill what the product's own leaves empty."""
	# Written straight: a save would queue the very rebuild this makes useless.
	family = get_family(product)
	if not family:
		return
	meta = frappe.get_meta("Website Item")
	followed = get_followed_names(product, family)
	names = [row.name for row in family]
	before = frappe.get_doc("Website Item", followed[0]) if followed else None
	page = {"parent": names[0], "parenttype": "Website Item"}
	values = clean("Website Item", values, name=names[0])
	for_all = clean("Website Item", for_all or {}, name=names[0])
	written = [(field, value, followed if value else names) for field, value in values.items()]
	written += [(field, value, names) for field, value in for_all.items()]
	for field, value, targets in written:
		if targets and meta.has_field(field):
			frappe.db.set_value("Website Item", {"name": ["in", targets]}, field, value)
	for field, rows in (tables or {}).items():
		targets = followed if rows else names
		if not targets or not meta.has_field(field):
			continue
		doctype = meta.get_field(field).options
		rows = [clean(doctype, row, **page) for row in rows]
		frappe.db.delete(
			doctype, {"parent": ["in", targets], "parenttype": "Website Item", "parentfield": field}
		)
		for name in targets:
			for idx, row in enumerate(rows, 1):
				insert_row(doctype, name, field, idx, row)
	for name in names:
		frappe.clear_document_cache("Website Item", name)
	if before:
		keep_history(before)
	from commera.localization import theme_store  # it reads the pages through this module

	theme_store.mark_changed(followed)


def keep_history(before) -> None:
	"""The line a save leaves in the timeline of the page: who replaced which text, and the text itself."""
	version = frappe.new_doc("Version")
	if version.update_version_info(before, frappe.get_doc("Website Item", before.name)):
		version.insert(ignore_permissions=True)


def clean(doctype: str, values: dict, **place) -> dict:
	"""`values` as a save keeps them: a picture pasted in a text becomes a file, then the HTML is filtered. `place` is the
	document the file is attached to."""
	doc = frappe.new_doc(doctype)
	doc.update({**values, **place})
	for field, value in values.items():
		df = doc.meta.get_field(field)
		# Frappe does it for a « Text Editor » alone, and the filter then drops the picture pasted in a tab, an « HTML
		# Editor ». Public, as the page that shows it.
		if value and df and df.fieldtype in ("Text Editor", "HTML Editor"):
			doc.set(field, extract_images_from_html(doc, value, is_private=False))
	doc._sanitize_content()
	return {field: doc.get(field) for field in values}


def take_item_descriptions(product: str) -> None:
	"""The description of each Website Item of the product is its item's again: another one would show in its place."""
	family = get_family(product)
	item, sheet = frappe.qb.DocType("Item"), frappe.qb.DocType("Website Item")
	texts = frappe.qb.from_(sheet).join(item).on(item.name == sheet.item_code)
	texts = texts.select(sheet.name, sheet.description, item.description)
	for chunk in create_batch([row.name for row in family], IN_CLAUSE_CHUNK_SIZE):
		for name, said, of_item in texts.where(sheet.name.isin(chunk)).run():
			if cstr(said) != cstr(of_item):
				frappe.db.set_value("Website Item", name, "description", of_item)


def insert_row(doctype: str, parent: str, parentfield: str, idx: int, values: dict) -> None:
	place = {"parent": parent, "parenttype": "Website Item", "parentfield": parentfield, "idx": idx}
	name = frappe.generate_hash(length=10)
	row = frappe.get_doc({"doctype": doctype, "name": name, **place, **values})
	row.creation = row.modified = now()
	row.owner = row.modified_by = frappe.session.user
	row.db_insert()


def get_family(product: str) -> list:
	"""The Website Items of the product and of its variants, in the order the follow reads them."""
	if not has_website_items():
		return []
	codes = [product, *frappe.get_all("Item", filters={"variant_of": product}, pluck="name")]
	family = []
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		filters = {"item_code": ["in", chunk]}
		family += frappe.get_all("Website Item", filters=filters, fields=["name", "item_code", "published"])
	return sorted(family, key=lambda row: row.name)


def get_followed_names(product: str, family: list) -> list:
	"""The product's own Website Item, and the first published variant's while its own is offline: the one the content is
	read from (migration.get_website_rows), today and once the product goes online."""
	own = [row for row in family if row.item_code == product]
	if any(row.published for row in own):
		return [row.name for row in own]
	variant = next((row for row in family if row.published and row.item_code != product), None)
	return [row.name for row in own] + ([variant.name] if variant else [])


def copy_brand(product: str, before: str, after: str) -> None:
	"""A product's brand changed: its Website Items that still said the same brand follow, the variants' too."""
	if not has_website_items():
		return
	codes = [product, *frappe.get_all("Item", filters={"variant_of": product}, pluck="name")]
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		for row in frappe.get_all(
			"Website Item", filters={"item_code": ["in", chunk]}, fields=["name", "brand"]
		):
			if cstr(row.brand) == before:
				frappe.db.set_value("Website Item", row.name, "brand", after)


def get_website_item_names(item_codes: list) -> list:
	if not has_website_items():
		return []
	names = []
	for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		names += frappe.get_all("Website Item", filters={"item_code": ["in", chunk]}, pluck="name")
	return names
