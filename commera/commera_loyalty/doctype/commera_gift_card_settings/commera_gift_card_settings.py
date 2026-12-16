# //// Neoffice — added file (no upstream equivalent). The gift cards the shop sells.
# A card already sold is money owed: the checkout always takes it, there is no switch for that.
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.data import flt


class CommeraGiftCardSettings(Document):
	def validate(self):
		if any(amount <= 0 for amount in self.get_amounts()):
			frappe.throw(_("Write the amounts of the gift card as numbers above zero, separated by commas."))
		if self.gift_card_item and not (self.get_amounts() or self.allow_custom_amount):
			frappe.throw(_("Give at least one amount, or let the customer choose one."))

	def on_update(self):
		if self.gift_card_item:
			# The shop sells only what has a price; the amount chosen on the page replaces it (product.py).
			ensure_price(self.gift_card_item, min(self.get_amounts() or [1]))

	def get_amounts(self) -> list[float]:
		return [flt(part) for part in (self.amounts or "").replace(";", ",").split(",") if part.strip()]


def ensure_price(item_code: str, rate: float):
	price_list = frappe.db.get_single_value("Commera Settings", "sale_price_list")
	if not price_list or frappe.db.exists("Item Price", {"item_code": item_code, "price_list": price_list}):
		return
	price = {"doctype": "Item Price", "item_code": item_code, "price_list": price_list}
	frappe.get_doc({**price, "price_list_rate": rate, "selling": 1}).insert(ignore_permissions=True)
