# //// Neoffice — added file (no upstream equivalent). What the vendored engine does not tell the gateway of a payment
# //// request, kept out of upstream's own file.
import frappe
from bwh_payments_core.engine.payment_request import GatewayPaymentRequestMixin

from commera.commera_swiss_payments import wallee_fields
from commera.commera_swiss_payments.twint_account import paid_to
from commera.localization.street import get_street_line


class NeoPaymentRequestMixin(GatewayPaymentRequestMixin):
	def create_session(self):
		"""The engine does not say which company is paid: TWINT has an account for each. Nor whose cart it is: Wallee is told
		where the goods go."""
		with paid_to(self.company), wallee_fields.opening(self):
			super().create_session()

	def get_customer_details(self) -> dict:
		"""The engine leaves out the postcode, which PayPal's card form then asks for again, and the house number where the
		site keeps it apart from the street (erpnextswiss)."""
		details = super().get_customer_details()
		if details["address"]:
			address = frappe.get_cached_doc("Address", self.customer_address)
			details["address"] |= {"line1": get_street_line(address), "pincode": address.pincode}
		return details
