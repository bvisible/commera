# //// Neoffice — vendored copy of bwh-payments-core 0.1.1 (MIT); see VENDORED.md. To remove when the fleet runs Python 3.14.
from dataclasses import dataclass


@dataclass(frozen=True)
class Doctypes:
	payment_request: str = "Gateway Payment Request"
	refund: str = "Gateway Refund"
	profile: str = "Payment Gateway Profile"


DEFAULT_DOCTYPES = Doctypes()
