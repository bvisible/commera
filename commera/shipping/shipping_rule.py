from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import cint, flt  # //// Neoffice — cint

from commera.shipping.pricing import get_covering_bands  # //// Neoffice
from commera.shipping.shown_total import judges_as_the_shop_says  # //// Neoffice


class StoreShippingRule:
	# //// Neoffice — the store's own rule reads the total as the shop says it (shipping/shown_total.py): « free from 100 »
	# //// was charged on some carts of 100, whose lines make a cent less before tax. The other rules apply as before.
	@judges_as_the_shop_says
	def apply(self, doc):
		"""Same calculation as ERPNext ShippingRule.apply without loading full Address docs twice."""
		# //// Neoffice — our ERPNext fork prices « Multiple Constraints » and keeps a 0 charge (maintenance#1466): where
		# //// ERPNext is ours its own `apply` runs, or this copy of upstream's priced such a rule at 0.
		if hasattr(self, "get_shipping_amount_from_multiple_constraints"):
			return super().apply(doc)

		if self.countries:
			self.validate_countries(doc)

		shipping_amount = 0.0
		if self.calculate_based_on == "Net Total":
			shipping_amount = self.get_shipping_amount_from_rules(self.get_net_total(doc))
		elif self.calculate_based_on == "Net Weight":
			shipping_amount = self.get_shipping_amount_from_rules(doc.total_net_weight)
		elif self.calculate_based_on == "Fixed":
			shipping_amount = self.shipping_amount

		if doc.currency != doc.company_currency:
			shipping_amount = flt(shipping_amount / doc.conversion_rate, 2)

		self.add_shipping_rule_to_tax_table(doc, shipping_amount)

	# //// Neoffice — the `apply` above calls `get_net_total`, which no released ERPNext has (read in 15 and 16 on
	# //// 23.12.2026). ERPNext's own answers where it has one; to remove once the one of the fleet does.
	def get_net_total(self, doc):
		parent = getattr(super(), "get_net_total", None)
		return parent(doc) if parent else doc.base_net_total

	# //// Neoffice — a line ticked « free » charges nothing, whatever amount was left in it: the shop says it is free.
	def get_shipping_amount_from_rules(self, value):
		bands = get_covering_bands(self.conditions, flt(value))
		if bands and cint(bands[0].get("free_shipping")):
			return 0.0
		return super().get_shipping_amount_from_rules(value)

	def validate_countries(self, doc):
		if not self.countries:
			return
		address_name = _get_shipping_address_name(doc)
		if not address_name:
			return
		shipping_country = frappe.get_cached_value("Address", address_name, "country")
		if not shipping_country:
			frappe.throw(
				_("Shipping Address does not have country, which is required for this Shipping Rule")
			)
		if shipping_country not in [d.country for d in self.countries]:
			frappe.throw(
				_("Shipping rule not applicable for country {0} in Shipping Address").format(shipping_country)
			)

	def validate_from_to_values(self):
		if self.calculate_based_on == "Fixed":
			return super().validate_from_to_values()

		for conditions in self.get_conditions_by_option():
			with self.scoped_to(conditions):
				super().validate_from_to_values()

	def validate_overlapping_shipping_rule_conditions(self):
		for conditions in self.get_conditions_by_option():
			with self.scoped_to(conditions):
				super().validate_overlapping_shipping_rule_conditions()

	def get_conditions_by_option(self) -> list[list]:
		conditions_by_option = {}
		for condition in self.get("conditions"):
			conditions_by_option.setdefault(condition.get("shipping_service"), []).append(condition)
		return list(conditions_by_option.values())

	@contextmanager
	def scoped_to(self, conditions: list):
		all_conditions = self.conditions
		self.conditions = conditions
		try:
			yield
		finally:
			self.conditions = all_conditions


def _get_shipping_address_name(doc) -> str | None:
	for fieldname in ("shipping_address_name", "shipping_address"):
		field = doc.meta.get_field(fieldname)
		if field and field.fieldtype == "Link" and doc.get(fieldname):
			return doc.get(fieldname)
	return None
