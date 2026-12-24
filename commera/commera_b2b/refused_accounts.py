# //// Neoffice — added file (no upstream equivalent)
"""A customer who asked for a business account and was told no: the day and the reason, on the Customer. Upstream keeps the
answer alone (`commera_b2b_status`), and says « Rejected » too of an access taken back."""

from frappe.utils import now_datetime

REFUSED_ON, REFUSAL_REASON = "commera_b2b_refused_on", "commera_b2b_refusal_reason"


def note_answer(customer, status: str) -> None:
	"""Before `status` is written over the one they have. The reason of an earlier refusal goes with it."""
	refused = status == "Rejected" and customer.commera_b2b_status == "Pending"
	if refused or status == "Approved":
		customer.set(REFUSED_ON, now_datetime() if refused else None)
		customer.set(REFUSAL_REASON, None)
