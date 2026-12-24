# //// Neoffice — added file (no upstream equivalent). An order collected in store, paid there.
from frappe.model.document import Document

from commera.commera_b2b.offline import PayAtPickup


class PayatPickupPaymentSettings(Document, PayAtPickup):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		enabled: DF.Check
	# end: auto-generated types
