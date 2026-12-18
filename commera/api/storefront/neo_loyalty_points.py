# //// Neoffice — added file (no upstream equivalent). The shopper's loyalty points on the cart (commera_loyalty).
from frappe import whitelist
from frappe.rate_limiter import rate_limit
from frappe.utils.data import cint

from commera.sdk import cart as cart_sdk
from commera.sdk.types import PricedCart


@whitelist(methods=["POST"])
@rate_limit(limit=60, seconds=60 * 60, user_based=True)
def set_cart_points(
	points: int,
) -> PricedCart:  # permission-check: ok the shopper's own cart, from their session; points come from their customer's balance
	"""Take points off the signed-in shopper's cart; 0 gives them back."""
	return cart_sdk.set_loyalty_points(cint(points))
