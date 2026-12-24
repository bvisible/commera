import frappe
from frappe.utils import add_to_date, now_datetime  # //// Neoffice — get_url comes from commera.shop

from commera import shop  # //// Neoffice — the shop a shopper asked in
from commera.analytics import carts as cart_records  # //// Neoffice — see delete_old_draft_quotations
from commera.commera_swiss_payments.bridge import get_paid_after_closing  # //// Neoffice
from commera.localization import StorefrontLanguages
from commera.notifications import get_back_in_stock_context, is_customer_email_enabled, send_customer_email
from commera.webshop_catalog import restock  # //// Neoffice
from commera.webshop_catalog.stock import get_store_warehouses  # //// Neoffice


def send_product_back_in_stock_email(doc, method):
	ecommerce_warehouse = frappe.get_cached_value(
		"Commera Settings", "Commera Settings", "ecommerce_warehouse"
	)
	# //// Neoffice — any warehouse of the store's group; the voucher is read for the one that moved.
	if doc.warehouse not in get_store_warehouses(ecommerce_warehouse):
		return
	# The jobs read the voucher, which a worker sees only after this transaction commits.
	if doc.voucher_type == "Stock Entry":
		frappe.enqueue(
			send_product_in_stock_email_stock_entry,
			enqueue_after_commit=True,
			doc=doc,
			warehouse=doc.warehouse,  # //// Neoffice
		)

	if doc.voucher_type == "Purchase Receipt":
		frappe.enqueue(
			send_product_in_stock_email_purchase_receipt,
			enqueue_after_commit=True,
			doc=doc,
			warehouse=doc.warehouse,  # //// Neoffice
		)

	if doc.voucher_type == "Stock Reconciliation":
		frappe.enqueue(
			send_product_in_stock_email_stock_reconciliation,
			enqueue_after_commit=True,
			doc=doc,
			warehouse=doc.warehouse,  # //// Neoffice
		)


def read_voucher(doctype: str, name: str):
	"""//// Neoffice — None once it is deleted: it brought nothing back, and upstream's job failed on it."""
	return frappe.get_doc(doctype, name) if frappe.db.exists(doctype, name) else None


def send_product_in_stock_email_stock_entry(doc, warehouse):
	voucher = read_voucher("Stock Entry", doc.voucher_no)  # //// Neoffice

	if not voucher or not voucher.stock_entry_type == "Material Receipt":
		return

	for item in voucher.items:
		if not item.t_warehouse == warehouse:
			continue
		notify_users_if_item_in_stock(item.item_code)


def send_product_in_stock_email_purchase_receipt(doc, warehouse):
	voucher = read_voucher("Purchase Receipt", doc.voucher_no)  # //// Neoffice

	if not voucher or not voucher.set_warehouse == warehouse:
		return

	for item in voucher.items:
		notify_users_if_item_in_stock(item.item_code)


def send_product_in_stock_email_stock_reconciliation(doc, warehouse):
	voucher = read_voucher("Stock Reconciliation", doc.voucher_no)  # //// Neoffice

	for item in voucher.items if voucher else ():
		if not item.warehouse == warehouse:
			continue
		notify_users_if_item_in_stock(item.item_code)


def notify_users_if_item_in_stock(item_code):
	if not is_customer_email_enabled("back_in_stock"):
		return
	color_size_item = frappe.get_all(
		"Color Size Item",
		{"item_code": item_code, "parenttype": "Style Attribute Variant"},
		limit=1,
		pluck="parent",
	)
	if not color_size_item:
		return
	style_attribute_variant = frappe.get_cached_doc(
		"Style Attribute Variant",
		color_size_item[0],
		fields=["route", "is_published", "display_name"],
	)
	if not style_attribute_variant.is_published:
		return
	user_subscriptions = frappe.get_all(
		"OOS Notify Subscription",
		filters={"item": item_code, "notified": False},
		pluck="user",
	)
	if not user_subscriptions:
		return
	# //// Neoffice — a stock count can also empty the shelf, and a receipt be owed to other orders.
	if not restock.is_back(item_code):
		return
	shops = restock.get_shops(item_code)  # //// Neoffice — the shop each one asked in

	# //// Neoffice — the link opens on the size that is back, not on the page's first one.
	path = restock.get_path(
		style_attribute_variant.route,
		[size.item_code for size in style_attribute_variant.sizes],
		item_code,
	)

	context = get_back_in_stock_context(item_code, style_attribute_variant)
	subscribers = {
		user.name: user
		for user in frappe.get_all(
			"User",
			filters={"name": ("in", user_subscriptions)},
			fields=["name", "email", "first_name", "language"],
		)
	}
	languages = StorefrontLanguages.load()
	for user in user_subscriptions:
		# Claimed before sending: two stock updates for the same item run this at once, and only the job
		# that flips the flag sends the email.
		if not claim_oos_subscription(item_code, user):
			continue
		subscriber = subscribers.get(user) or frappe._dict()
		language = languages.find(subscriber.language) or languages.default
		try:
			send_customer_email(
				"back_in_stock",
				[subscriber.email or user],
				{
					**context,
					# //// Neoffice — the public price only to who pays it, and a link to the shop they asked in.
					"product": restock.get_product_for(context["product"], user, shops.get(user)),
					"first_name": subscriber.first_name,
					"product_url": shop.get_url(f"/{language.code.lower()}{path}", shops.get(user)),
				},
				language=subscriber.language,
				now=True,
			)
		except Exception as e:
			set_oos_notified(item_code, user, notified=False)
			frappe.log_error(
				title="Error sending Item in stock email",
				message=e,
				reference_doctype="OOS Notify Subscription",
				reference_name=user,
			)


def claim_oos_subscription(item_code: str, user: str) -> bool:
	return set_oos_notified(item_code, user, notified=True)


def set_oos_notified(item_code: str, user: str, notified: bool) -> bool:
	subscription = frappe.qb.DocType("OOS Notify Subscription")
	(
		frappe.qb.update(subscription)
		.set(subscription.notified, int(notified))
		.where(
			(subscription.item == item_code)
			& (subscription.user == user)
			& (subscription.notified == int(not notified))
		)
	).run()
	# The update row-locks the subscription until this job commits, so a second job waits, then matches
	# nothing.
	return frappe.db._cursor.rowcount > 0


def delete_notified_oos():
	frappe.db.delete("OOS Notify Subscription", {"notified": True})


# //// Neoffice — the pending Newsletter confirmations live in the database (see commera.sdk.shop).
def delete_expired_newsletter_confirmations():
	from commera.sdk import (
		neo_shop,  # //// Neoffice
		shop,
	)

	neo_shop.delete_expired_newsletter_confirmations()  # //// Neoffice


def delete_old_draft_quotations():
	cutoff_time = add_to_date(now_datetime(), hours=-6)

	old_drafts = frappe.get_all(
		"Quotation",
		filters={
			"docstatus": 0,
			"creation": ("<", cutoff_time),
			"order_type": "Shopping Cart",
		},
		pluck="name",
	)
	# A cart with a payment still open is where sync_pending_gateway_payments places the order: keep it
	# until that payment settles, however old the cart itself is.
	paying = set(
		frappe.get_all(
			"Gateway Payment Request",
			# //// Neoffice — Paid on a cart is money without an order: its cart is kept too.
			filters={
				"ref_doctype": "Quotation",
				"ref_docname": ("in", old_drafts),
				"status": ("in", ("Pending", "Paid")),
			},
			pluck="ref_docname",
		)
		if old_drafts
		else ()
	)
	for quotation in old_drafts:
		if quotation in paying:
			continue
		try:
			former = cart_records.get_former_cart(
				quotation
			)  # //// Neoffice — the former shop's carts still count
			frappe.delete_doc("Quotation", quotation)
			cart_records.keep_former_cart(quotation, former)  # //// Neoffice
		except Exception as e:
			frappe.log_error(title=frappe._("Error in deleting the quotation {0}: {1}").format(quotation, e))


# //// Neoffice — the window is a parameter: the daily run below asks about older payments.
def sync_pending_gateway_payments(oldest_hours: int = 6, newest_minutes: int = 10):
	"""Settle checkouts the shopper's browser never confirmed, so captured money always reaches an order."""
	# //// Neoffice — past six hours the daily run below still asks, for a week; then it is manual.
	# delete_old_draft_quotations keeps the draft cart of a Pending request, so it can still be ordered.
	now = now_datetime()
	# Upper bound skips requests too new to have settled - the shopper is likely still on the gateway.
	# //// Neoffice — the window of this run (parameters above).
	window = ("between", [add_to_date(now, hours=-oldest_hours), add_to_date(now, minutes=-newest_minutes)])
	# Oldest money first: those are the requests closest to losing the draft cart they point at.
	pending_requests = frappe.get_all(
		"Gateway Payment Request",
		filters={"status": "Pending", "creation": window},
		order_by="creation asc",
		pluck="name",
	)
	for payment_request in pending_requests:
		sweep_payment_request(payment_request, "sync_status")

	# An unconfirmed request expired while the gateway still said processing; it may settle later.
	unconfirmed_requests = frappe.get_all(
		"Gateway Payment Request",
		filters={"status": "Expired", "status_reason_code": "unconfirmed", "creation": window},
		pluck="name",
	)
	for payment_request in unconfirmed_requests:
		sweep_payment_request(payment_request, "record_late_payment")

	# //// Neoffice — paid at the provider after the request closed (a second card after a refused one).
	for payment_request in get_paid_after_closing(window):
		sweep_payment_request(payment_request, "take_late_payment")


def sweep_payment_request(payment_request: str, method: str):
	# Savepoint, not a bare rollback: a full rollback would discard every order the sweep already placed.
	savepoint = f"sweep_{payment_request}"
	try:
		frappe.db.savepoint(savepoint)
		getattr(frappe.get_doc("Gateway Payment Request", payment_request), method)()
		frappe.db.commit()
	except Exception:
		frappe.db.rollback(save_point=savepoint)
		frappe.log_error(
			title="Pending gateway payment sweep failed",
			reference_doctype="Gateway Payment Request",
			reference_name=payment_request,
		)
		frappe.db.commit()


# //// Neoffice — a payment confirmed after six hours (TWINT, bank transfer) is still ordered, for a week.
def sync_late_gateway_payments():
	sync_pending_gateway_payments(oldest_hours=7 * 24, newest_minutes=6 * 60)
