# //// Neoffice — added file (no upstream equivalent). The gift cards the shop sells.
# A card already sold is money owed: the checkout always takes it, there is no switch for that.
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.data import flt

from commera.commera_loyalty.card_look import forget_pictures, read_photo
from commera.storefront_cache import bump_shop

SMALLEST_AMOUNT, LARGEST_AMOUNT = 10, 500


class CommeraGiftCardSettings(Document):
	def validate(self):
		if any(amount <= 0 for amount in self.get_amounts()):
			frappe.throw(_("Write the amounts of the gift card as numbers above zero, separated by commas."))
		if self.gift_card_item and not (self.get_amounts() or self.allow_custom_amount):
			frappe.throw(_("Give at least one amount, or let the customer choose one."))
		smallest, largest = self.get_limits()
		if self.allow_custom_amount and smallest > largest:
			frappe.throw(_("The smallest amount of the gift card is above the largest one."))
		if self.card_photo and not read_photo(self.card_photo):
			frappe.throw(_("The photo of the gift card cannot be read. Choose a JPG or PNG image."))

	def on_update(self):
		if self.gift_card_item:
			# The shop sells only what has a price; the amount chosen on the page replaces it (product.py).
			ensure_price(self.gift_card_item, min(self.get_amounts() or [1]))
		forget_pictures()
		bump_shop()  # the page that sells the card is kept drawn

	def get_amounts(self) -> list[float]:
		return [flt(part) for part in (self.amounts or "").replace(";", ",").split(",") if part.strip()]

	def get_limits(self) -> tuple[float, float]:
		"""Between what and what a shopper may write an amount."""
		return flt(self.min_amount) or SMALLEST_AMOUNT, flt(self.max_amount) or LARGEST_AMOUNT


def ensure_price(item_code: str, rate: float):
	price_list = frappe.db.get_single_value("Commera Settings", "sale_price_list")
	if not price_list:
		return
	filters = {"item_code": item_code, "price_list": price_list}
	fields = ["name", "price_list_rate", "customer"]
	# A price kept for one customer says nothing of what everyone else pays.
	prices = [row for row in frappe.get_all("Item Price", filters=filters, fields=fields) if not row.customer]
	if any(flt(price.price_list_rate) > 0 for price in prices):
		return
	if prices:
		# The webshop sold its card at a price of zero, the amount being the buyer's: this shop sells nothing at zero.
		price = frappe.get_doc("Item Price", prices[0].name)
		price.price_list_rate = rate
		price.save(ignore_permissions=True)
		return
	price = {"doctype": "Item Price", "item_code": item_code, "price_list": price_list}
	frappe.get_doc({**price, "price_list_rate": rate, "selling": 1}).insert(ignore_permissions=True)
