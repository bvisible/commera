# //// Neoffice — added file (no upstream equivalent). The gift cards the shop sells.
# A card already sold is money owed: the checkout always takes it, there is no switch for that.
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.data import flt

from commera.commera_loyalty.card_look import forget_pictures, read_photo
from commera.commera_loyalty.card_price import show_new_amounts, withdraw_former_cards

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
		forget_pictures()
		before = self.get_doc_before_save()
		former = before and before.gift_card_item
		show_new_amounts([self.gift_card_item, former])
		withdraw_former_cards([former])

	def get_amounts(self) -> list[float]:
		return [flt(part) for part in (self.amounts or "").replace(";", ",").split(",") if part.strip()]

	def get_limits(self) -> tuple[float, float]:
		"""Between what and what a shopper may write an amount."""
		return flt(self.min_amount) or SMALLEST_AMOUNT, flt(self.max_amount) or LARGEST_AMOUNT
