# //// Neoffice — added file (no upstream equivalent)
"""A product as the shop shows it. The type came from the webshop on 2026-12-24 with its table and its rows; while the
webshop is installed its own class extends this one (its hook `override_doctype_class`) and serves the product page."""

import frappe
from frappe import _
from frappe.utils import cstr, random_string
from frappe.website.website_generator import WebsiteGenerator

# On the Item only where the webshop put them: a `fetch_from` would stop every save on a site born without it.
CONDITION_FIELDS = ("item_condition", "condition_grade", "condition_of_item", "condition_details")


class WebsiteItem(WebsiteGenerator):
	website = frappe._dict(page_title_field="web_item_name", condition_field="published", no_cache=1)

	def autoname(self):
		# A series, because two items may bear the same name.
		from frappe.model.naming import get_default_naming_series, make_autoname

		naming_series = get_default_naming_series("Website Item")
		if not self.name and naming_series:
			self.name = make_autoname(naming_series, doc=self)

	def validate(self):
		super().validate()
		if not self.item_code:
			frappe.throw(_("Item Code is required"), title=_("Mandatory"))
		self.take_the_condition_of_the_item()
		self.validate_duplicate_website_item()
		self.validate_website_image()

	def take_the_condition_of_the_item(self):
		"""New or used is said here. Only the one just made of an item the webshop had marked takes what that item says."""
		meta = frappe.get_meta("Item")
		if not self.is_new() or self.item_condition not in (None, "", "New"):
			return
		if not meta.has_field("item_condition"):
			return
		carried = [field for field in CONDITION_FIELDS if meta.has_field(field)]
		said = frappe.db.get_value("Item", self.item_code, carried, as_dict=True) or {}
		model = frappe.db.get_value("Item", self.item_code, "variant_of")
		# What a size only repeats of its product is the shop's to say, once the product has its sheet.
		if model and frappe.db.exists("Website Item", {"item_code": model}):
			if said == frappe.db.get_value("Item", model, carried, as_dict=True):
				return
		self.update(said)

	def validate_duplicate_website_item(self):
		existing = frappe.db.exists("Website Item", {"item_code": self.item_code})
		if existing and existing != self.name:
			message = _("Website Item already exists against Item {0}").format(frappe.bold(self.item_code))
			frappe.throw(message, title=_("Already Published"))

	def validate_website_image(self):
		"""The picture is public, or the visitors do not see it."""
		if frappe.flags.in_import or not self.website_image:
			return
		files = frappe.get_all(
			"File",
			filters={"file_url": self.website_image},
			fields=["is_private"],
			order_by="is_private asc",
			limit_page_length=1,
		)
		if not files:
			frappe.msgprint(
				_("Website Image {0} attached to Item {1} cannot be found").format(
					self.website_image, self.name
				)
			)
			self.website_image = None
		elif files[0].is_private:
			frappe.msgprint(_("Website Image should be a public file or website URL"))
			self.website_image = None

	def make_route(self):
		"""Called by WebsiteGenerator for a published item that has no address yet."""
		# Only the webshop gives a category an address: on a site born without it, the page's own name is the address.
		has_address = frappe.get_meta("Item Group").has_field("route")
		category = cstr(frappe.db.get_value("Item Group", self.item_group, "route")) if has_address else ""
		return f"{category}/{self.scrub(f'{self.item_name or self.item_code}-{random_string(5)}')}"

	def get_context(self, context):
		"""The shop serves its products at their own addresses: without the webshop, this one is no page."""
		raise frappe.PageDoesNotExistError

	@frappe.whitelist()
	def copy_specification_from_item_group(self):
		self.set("website_specifications", [])
		if not self.item_group:
			return
		for row in frappe.get_all(
			"Item Website Specification",
			filters={"parent": self.item_group, "parenttype": "Item Group"},
			fields=["label", "description"],
			order_by="idx asc",
		):
			self.append("website_specifications", row)


def on_doctype_update():
	# A Text column needs a length to be indexed.
	frappe.db.add_index("Website Item", ["route(500)"])
