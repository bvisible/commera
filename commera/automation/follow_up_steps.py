# //// Neoffice — added file (no upstream equivalent)
"""The two steps of an automation that writes after an order, for Frappe 16's engine and, through `quest_nodes.py`, for
Quest. The rules are in `follow_ups.py`."""

import html
from typing import ClassVar

import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera.abandoned_checkout.recovery import get_unsubscribe_url
from commera.automation import follow_ups
from commera.automation.actions import (
	STORE_EMAIL_OUTPUT_SCHEMA,
	AutomationAction,
	AutomationParamError,
	execute_store_email,
	render_store_email,
	validate_button_url,
)
from commera.shop import STAMP_FIELD, get_origin

TEXT_FIELDS = ("subject", "heading", "message", "button_label")


def require_order(label: str, doctype: str | None):
	if doctype and doctype != "Sales Order":
		raise AutomationParamError(
			_("{0} is not supported on {1}.").format(label, doctype), fieldname="target"
		)


class ChooseOrders(AutomationAction):
	action_type = "ChooseOrders"
	label = "Choose the orders"
	description = "The follow-up emails after this step leave only for the orders that hold this product or this category."
	applicable_doctypes: ClassVar[list] = ["Sales Order"]
	transactional = True
	required_permission: ClassVar[str | None] = "read"
	output_schema: ClassVar[dict] = {"in_scope": {"fieldtype": "Check"}, "items": {"fieldtype": "JSON"}}
	params_schema: ClassVar[list] = [
		{
			"fieldname": "product",
			"label": "Product",
			"fieldtype": "Link",
			"options": "Item",
			"description": "Leave both empty to write after every order.",
		},
		{"fieldname": "category", "label": "Category", "fieldtype": "Link", "options": "Item Group"},
	]

	def validate(self, params: dict, doctype: str):
		require_order(self.label, doctype)
		try:
			follow_ups.find_products(products_of(params))
		except frappe.ValidationError as error:
			raise AutomationParamError(cstr(error), fieldname="product") from error
		for category in categories_of(params):
			if not frappe.db.exists("Item Group", category):
				raise AutomationParamError(
					_("No category is called {0}.").format(category), fieldname="category"
				)

	def execute(self, doc, params: dict, context: dict):
		if not doc or doc.doctype != "Sales Order":
			raise AutomationParamError(_("This step needs an order."))
		chosen = follow_ups.choose(doc, products_of(params), categories_of(params))
		detail = _("Goes on") if chosen["in_scope"] else follow_ups.reasons()["out_of_scope"]
		return {"detail": detail, **chosen}


def products_of(params: dict) -> list[str]:
	"""Quest's editor takes several (`products`), Frappe 16's one (`product`)."""
	return [value for value in [*as_list(params.get("products")), params.get("product")] if value]


def categories_of(params: dict) -> list[str]:
	return [value for value in [*as_list(params.get("categories")), params.get("category")] if value]


def as_list(value) -> list:
	return list(value) if isinstance(value, list | tuple) else [value]


class SendFollowUpEmail(AutomationAction):
	action_type = follow_ups.FOLLOW_UP_ACTION
	label = "Send follow-up email"
	description = (
		"Write to the buyer about what they ordered, only while they accept it and the order stands."
	)
	applicable_doctypes: ClassVar[list] = ["Sales Order"]
	transactional = False
	required_permission: ClassVar[str | None] = "read"
	output_schema: ClassVar[dict] = STORE_EMAIL_OUTPUT_SCHEMA
	params_schema: ClassVar[list] = [
		{
			"fieldname": "subject",
			"label": "Subject",
			"fieldtype": "Data",
			"reqd": 1,
			"description": "{product}, {order} and {customer} are filled in for each buyer.",
		},
		{"fieldname": "heading", "label": "Heading", "fieldtype": "Data"},
		{"fieldname": "message", "label": "Message", "fieldtype": "Text Editor"},
		{"fieldname": "button_label", "label": "Button label", "fieldtype": "Data"},
		{
			"fieldname": "button_url",
			"label": "Button URL",
			"fieldtype": "Data",
			"description": "Leave empty to open the page of the product.",
		},
		{
			"fieldname": "unless_ordered_since",
			"label": "Only if the buyer has not ordered since",
			"fieldtype": "Check",
		},
		{
			"fieldname": "only_to_buy_again",
			"label": "Only for products not bought again and still for sale",
			"fieldtype": "Check",
		},
		{
			"fieldname": "asks_for_review",
			"label": "Asks for a review",
			"fieldtype": "Check",
			"description": "Leaves only if no other message has asked for one since the delivery.",
		},
	]

	def validate(self, params: dict, doctype: str):
		require_order(self.label, doctype)
		if not cstr(params.get("subject")).strip():
			raise AutomationParamError(_("Write a subject."), fieldname="subject")
		for field in TEXT_FIELDS:
			if word := follow_ups.find_unknown_word(params.get(field)):
				raise AutomationParamError(
					_("The shop does not know what to write for {0}. Write {1}, {2} or {3}.").format(
						word, "{product}", "{order}", "{customer}"
					),
					fieldname=field,
				)
		if raw_url := cstr(params.get("button_url")).strip():
			validate_button_url(raw_url)

	def execute(self, doc, params: dict, context: dict):
		"""Frappe 16's engine. A run that waits goes on after its flow is switched off, so this looks for it."""
		if not doc or doc.doctype != "Sales Order":
			raise AutomationParamError(_("This step needs an order."))
		outputs = (context or {}).get("steps") or {}
		rule = (context or {}).get("rule")
		if rule and not frappe.flags.get("in_automation_trial"):
			if not cint(frappe.db.get_value("Automation Flow", rule.name, "enabled")):
				return skipped("off")
		reason = follow_ups.why_ended(
			doc,
			started_by=((context or {}).get("payload") or {}).get("commerce_event"),
			starts_at_handover=True,
			outputs=outputs,
		)
		if reason:
			return skipped(reason)
		return send(
			doc,
			params,
			context,
			automation=rule.name if rule else "",
			step=get_step_key(params, context),
			outputs=outputs,
		)


def get_step_key(params: dict, context: dict) -> str:
	"""The engine does not tell an action which step it is: the first one with these settings since the last wait."""
	run, row = (context or {}).get("run"), (context or {}).get("queue_row")
	steps = frappe.parse_json(run.actions_snapshot) if run and run.get("actions_snapshot") else []
	for step in steps[cint(row.get("resume_from_idx")) if row else 0 :]:
		if step.get("action_type") == SendFollowUpEmail.action_type:
			if (frappe.parse_json(step.get("params")) or {}) == params:
				return cstr(step.get("step_key"))
	return ""


def skipped(reason: str, recipient: str = "") -> dict:
	return {
		"detail": _("Skipped: {0}").format(follow_ups.reasons()[reason]),
		"status": "Skipped",
		"recipient": recipient,
		"subject": "",
	}


def send(order, params: dict, context: dict, *, automation: str, step: str, outputs: dict) -> dict:
	"""One email of one automation for one order, at most once."""
	from commera.emails.notifications import get_order_recipient

	if follow_ups.was_sent(order.name, automation, step):
		return skipped("already_sent")
	# Waiting for an approval, or held until its transfer arrives: this email does not leave, the next ones may.
	if order.docstatus == 0 or order.status == "On Hold":
		return skipped("not_confirmed")
	if cint(params.get("unless_ordered_since")) and follow_ups.bought_since(order):
		return skipped("ordered_again")
	asks_for_review = cint(params.get("asks_for_review"))
	if asks_for_review and follow_ups.is_review_asked(order, get_order_recipient(order)):
		return skipped("review_asked")
	items = follow_ups.chosen_items(order, outputs)
	if cint(params.get("only_to_buy_again")):
		items, reason = follow_ups.items_to_buy_again(order, items)
		if reason:
			return skipped(reason)

	def render(doc, params, context, brand, *, unsubscribe_url=""):
		return render_follow_up(doc, params, context, items)

	copy = {field: params.get(field) for field in (*TEXT_FIELDS, "button_url")}
	result = execute_store_email(SendFollowUpEmail.label, order, copy, context, render)
	if result["status"] == "Sent" and not frappe.flags.get("in_automation_trial"):
		follow_ups.mark_sent(order.name, automation, step)
		if asks_for_review:
			follow_ups.mark_review_asked(order.name)
	return result


def render_follow_up(order, params: dict, context: dict, items: list[str]) -> tuple[str, dict]:
	"""In the design, the language and the shop of the order, with a link to refuse the next ones."""
	from commera.emails.notifications import get_brand_context, get_order_recipient

	products = follow_ups.describe_products(order, items)
	button_url = cstr(params.get("button_url")).strip()
	page = next((product["url"] for product in products if product["url"]), None)
	copy = {
		**follow_ups.in_the_buyers_language({field: params.get(field) for field in TEXT_FIELDS}),
		"button_url": follow_ups.get_shop_link(order, button_url or page or "/products"),
	}
	if not (button_url or page):
		# "Write a review" of a product that left the shop would open the list of products.
		copy["button_label"] = _("Visit the shop")
	copy["button_label"] = cstr(copy["button_label"]).strip() or _("See the product")
	stamp = order.get(STAMP_FIELD)
	subject, email = render_store_email(
		order,
		copy,
		context,
		get_brand_context(order.company, origin=get_origin(stamp)),
		unsubscribe_url=get_unsubscribe_url(get_order_recipient(order), order.language, stamp),
	)

	# Filled last: a name that holds template tags or HTML stays text.
	values = {
		"product": products[0]["item_name"],
		"order": order.name,
		"customer": follow_ups.get_buyer_name(order),
	}
	args = email["args"]
	for field in ("subject", "preheader", "heading", "button_label"):
		args[field] = follow_ups.fill(args[field], values)
	escaped = {name: html.escape(cstr(value)) for name, value in values.items()}
	args["message_html"] = follow_ups.fill(args["message_html"], escaped)
	args["products"] = products[: follow_ups.MAX_PRODUCTS]
	return follow_ups.fill(subject, values), email
