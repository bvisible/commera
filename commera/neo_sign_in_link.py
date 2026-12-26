# //// Neoffice — added file (no upstream equivalent). Frappe rolls back a sign-in link, a GET: the cart moved to the shopper
# //// went back to a visitor who was no longer one. To remove when Frappe keeps what a sign-in by a link writes.
"""A visitor who comes in by a link keeps the cart they filled: it is moved again at the end of the request, in a transaction
of its own. A commit during the sign-in, or `frappe.local.flags.commit`, would validate what every other hook wrote."""

import frappe
from frappe.auth import SAFE_HTTP_METHODS

from commera.guest import get_guest_cart_key

NOT_KEPT = "Cart of a sign-in by a link not kept"


def remember_guest_cart(login_manager=None):
	"""on_session_creation hook, beside upstream's `keep_guest_cart`. A password is a POST: Frappe keeps what it writes."""
	request = getattr(frappe.local, "request", None)
	if request and request.method in SAFE_HTTP_METHODS:
		frappe.flags.cart_of_a_sign_in_link = get_guest_cart_key()


def keep_guest_cart_of_a_link(response=None):
	"""after_request hook: the request is committed or rolled back, its answer is ready and its cookies are not set yet."""
	cart_key = frappe.flags.pop("cart_of_a_sign_in_link", None)
	# An answer that is an error let nobody in: the cart stays the visitor's.
	if not cart_key or response is None or response.status_code >= 400:
		return
	from commera.commera_ecommerce.doctype.commera_cart.commera_cart import adopt_guest_cart

	# The webhooks of the request went with it, but not their list, and Frappe sends none while it holds something.
	frappe.local._webhook_queue = []
	cookies_to_delete = list(frappe.local.cookie_manager.to_delete)
	try:
		frappe.db.rollback()  # what another hook of the end of the request wrote is not ours to keep
		adopt_guest_cart(cart_key)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the cart, or the line that says why not, and no more
	except Exception:
		# They are signed in already, and their next sign-in tries again: nothing here may end their request.
		try:
			frappe.db.rollback()
			frappe.log_error(NOT_KEPT, frappe.get_traceback())
			frappe.db.commit()  # nosemgrep: frappe-manual-commit  # this line of the Error Log, and no more
		except Exception:
			frappe.logger().error(NOT_KEPT, exc_info=True)
	finally:
		# As after a password, whose sign-in forgets them: a cart that could not be moved is found again by its cookie.
		frappe.local.cookie_manager.to_delete = cookies_to_delete
