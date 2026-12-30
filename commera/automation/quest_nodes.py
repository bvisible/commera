# //// Neoffice — added file (no upstream equivalent)
"""Commera's store actions as Quest Automations steps (`quest_automation_extensions`); imports nothing from Quest.
ACTIONS is computed when Quest reads it, so its labels are in the reader's language."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt

from commera.abandoned_checkout import neo_closed_shop
from commera.abandoned_checkout.recovery import AUDIENCE_ANYONE, AUDIENCE_SUBSCRIBERS
from commera.abandoned_checkout.tracker import ABANDONED_CHECKOUT_DOCTYPE
from commera.automation import actions, follow_up_steps, follow_ups
from commera.automation.engine import IN_QUEST
from commera.automation.follow_ups import CHOOSE_ORDERS, FOLLOW_UP
from commera.discounts.records import SHOP
from commera.neo_order_access import EXCHANGE_FIELD

RECOVERY = "commera_recovery_email"
STORE_EMAIL = "commera_store_email"
EMAIL_TEMPLATE = "commera_email_template"
QUOTE_REMINDER = "commera_quote_reminder"
DISCOUNT_CODE = "commera_discount_code"
CUSTOMER_GROUP = "commera_customer_group"
PUBLISH_REVIEW = "commera_publish_review"

# What writes to the shopper of a cart left behind, and not to the team.
TO_THE_SHOPPER = (RECOVERY, STORE_EMAIL, EMAIL_TEMPLATE)

STORE_EVENT_DOCTYPE = "Commera Event"
ACTION_CLASSES = {
	RECOVERY: actions.SendAbandonedCheckoutEmail,
	STORE_EMAIL: actions.SendStoreEmail,
	EMAIL_TEMPLATE: actions.SendStoreEmailTemplate,
	QUOTE_REMINDER: actions.SendQuoteReminder,
	DISCOUNT_CODE: actions.GenerateDiscountCode,
	CUSTOMER_GROUP: actions.SetCustomerGroup,
	CHOOSE_ORDERS: follow_up_steps.ChooseOrders,
	FOLLOW_UP: follow_up_steps.SendFollowUpEmail,
}


def __getattr__(name: str):
	if name == "ACTIONS":
		return catalogue()
	raise AttributeError(name)


def catalogue() -> dict:
	"""The steps the Quest editor offers, with the name of each field and the values a closed one may take."""
	# Quest reads this for every step it validates: the lists are read from the database once per request.
	cached = getattr(frappe.local, "commera_quest_actions", None)
	if cached is not None and cached[0] == (frappe.local.lang, frappe.session.user):
		return cached[1]

	audiences = [
		{"value": AUDIENCE_SUBSCRIBERS, "label": _("Email Subscribers")},
		{"value": AUDIENCE_ANYONE, "label": _("Anyone")},
	]
	found = {
		RECOVERY: step(
			_("Send the abandoned cart email"),
			_(
				"Emails the shopper who left a cart, unless they ordered meanwhile, unsubscribed, or nothing is left in stock."
			),
			optional=["audience", "email_template"],
			types={"audience": "string", "email_template": "string"},
			labels={"audience": _("Send to"), "email_template": _("Email template")},
			choices={"audience": audiences, "email_template": email_templates()},
			defaults={"audience": AUDIENCE_SUBSCRIBERS},
			outputs={"status": _("Status"), "recipient": _("Recipient"), "suppression_reason": _("Reason")},
		),
		STORE_EMAIL: step(
			_("Send store email"),
			_("Sends an email in the shop's design to the shopper of this record, in their language."),
			required=["subject"],
			optional=[
				"heading",
				"message",
				"button_label",
				"button_url",
				"audience",
				"recipient_email",
				"minimum_total",
				"unless_ordered_since",
				"only_while_open",
			],
			types={
				"subject": "string",
				"heading": "string",
				"message": "string",
				"button_label": "string",
				"button_url": "string",
				"audience": "string",
				"recipient_email": "string",
				"minimum_total": "number",
				"unless_ordered_since": "boolean",
				"only_while_open": "boolean",
			},
			labels={
				"subject": _("Subject"),
				"heading": _("Heading"),
				"message": _("Message"),
				"button_label": _("Button label"),
				"button_url": _("Button URL"),
				"audience": _("Audience"),
				"recipient_email": _("Send to a different email (optional)"),
				"minimum_total": _("Only for orders from this amount"),
				"unless_ordered_since": _("Only if the shopper has not ordered since"),
				"only_while_open": _("Only while the quote is still open"),
			},
			choices={"audience": audiences},
			outputs={"status": _("Status"), "recipient": _("Recipient"), "subject": _("Subject")},
		),
		EMAIL_TEMPLATE: step(
			_("Send email template"),
			_("Sends a saved email template to the shopper of this record, in their language."),
			required=["email_template"],
			optional=["audience", "recipient_email"],
			types={"email_template": "string", "audience": "string", "recipient_email": "string"},
			labels={
				"email_template": _("Email template"),
				"audience": _("Audience"),
				"recipient_email": _("Send to a different email (optional)"),
			},
			choices={"email_template": email_templates(), "audience": audiences},
			outputs={"status": _("Status"), "recipient": _("Recipient"), "subject": _("Subject")},
		),
		QUOTE_REMINDER: step(
			_("Send quote reminder"),
			_("Email the buyer a link to their quote, only while they can still pay it."),
			required=["subject"],
			optional=["heading", "message", "button_label"],
			types={
				"subject": "string",
				"heading": "string",
				"message": "string",
				"button_label": "string",
			},
			labels={
				"subject": _("Subject"),
				"heading": _("Heading"),
				"message": _("Message"),
				"button_label": _("Button label"),
			},
			outputs={"status": _("Status"), "recipient": _("Recipient"), "subject": _("Subject")},
		),
		CHOOSE_ORDERS: step(
			_("Choose the orders"),
			_(
				"Goes on only with the orders that hold one of these products, or a product of one of these categories. Leave both empty to write after every order."
			),
			optional=["products", "categories"],
			types={"products": "array", "categories": "array"},
			labels={"products": _("Products (name or code)"), "categories": _("Categories")},
			choices={"categories": item_groups()},
			outputs={"in_scope": _("The order is concerned"), "items": _("Products concerned")},
		),
		FOLLOW_UP: step(
			_("Send follow-up email"),
			_(
				"Writes to the buyer about what they ordered. Nothing leaves if they unsubscribed, cancelled or sent everything back. Write {product}, {order} or {customer} where their name must appear."
			),
			required=["subject"],
			optional=[
				"heading",
				"message",
				"button_label",
				"button_url",
				"unless_ordered_since",
				"only_to_buy_again",
				"asks_for_review",
			],
			types={
				"subject": "string",
				"heading": "string",
				"message": "string",
				"button_label": "string",
				"button_url": "string",
				"unless_ordered_since": "boolean",
				"only_to_buy_again": "boolean",
				"asks_for_review": "boolean",
			},
			labels={
				"subject": _("Subject"),
				"heading": _("Heading"),
				"message": _("Message"),
				"button_label": _("Button label"),
				"button_url": _("Button URL (empty: the page of the product)"),
				"unless_ordered_since": _("Only if the buyer has not ordered since"),
				"only_to_buy_again": _("Only for products not bought again and still for sale"),
				"asks_for_review": _("Asks for a review (one for each delivery)"),
			},
			outputs={"status": _("Status"), "recipient": _("Recipient"), "subject": _("Subject")},
		),
		DISCOUNT_CODE: step(
			_("Generate discount code"),
			_("Creates a single-use code of one of the shop's discounts, for a later step to send."),
			required=["discount"],
			optional=["prefix"],
			types={"discount": "string", "prefix": "string"},
			labels={"discount": _("Discount"), "prefix": _("Code prefix")},
			choices={"discount": code_discounts()},
			outputs={"code": _("Code"), "discount": _("Discount")},
		),
		CUSTOMER_GROUP: step(
			_("Set customer group"),
			_("Moves the customer of this record into a customer group, such as VIP or wholesale."),
			required=["customer_group"],
			types={"customer_group": "string"},
			labels={"customer_group": _("Customer group")},
			choices={"customer_group": customer_groups()},
			outputs={
				"customer": _("Customer"),
				"customer_group": _("Customer group"),
				"changed": _("Changed"),
			},
		),
		PUBLISH_REVIEW: step(
			_("Publish the review"),
			_("Shows this product review on the shop."),
			# //// Neoffice — the context: alone, « Review » is the review of another app, not a shop review.
			outputs={"review": _("Review", context="Product review"), "changed": _("Changed")},
		),
	}
	frappe.local.commera_quest_actions = ((frappe.local.lang, frappe.session.user), found)
	return found


def step(
	label,
	help_text,
	*,
	required=(),
	optional=(),
	types=None,
	labels=None,
	choices=None,
	defaults=None,
	outputs=None,
):
	outputs = outputs or {}
	return {
		"label": label,
		"help": help_text,
		"description": help_text,
		"group": "Commera",
		"required": list(required),
		"optional": list(optional),
		"types": types or {},
		"labels": labels or {},
		"choices": choices or {},
		"defaults": defaults or {},
		"outputs": list(outputs),
		"output_labels": outputs,
	}


def email_templates() -> list[dict]:
	if not frappe.has_permission("Email Template", "read"):
		return []
	names = frappe.get_list("Email Template", pluck="name", order_by="name asc", limit=200)
	return [{"value": name, "label": name} for name in names]


def code_discounts() -> list[dict]:
	if not frappe.has_permission("Pricing Rule", "read"):
		return []
	rows = frappe.get_list(
		"Pricing Rule",
		filters={SHOP: 1, "custom_shop_method": "Code", "disable": 0},
		fields=["name", "title"],
		order_by="title asc",
		limit=200,
	)
	return [{"value": row.name, "label": row.title or row.name} for row in rows]


def customer_groups() -> list[dict]:
	if not frappe.has_permission("Customer Group", "read"):
		return []
	names = frappe.get_list(
		"Customer Group", filters={"is_group": 0}, pluck="name", order_by="name asc", limit=200
	)
	return [{"value": name, "label": _(name)} for name in names]


def item_groups() -> list[dict]:
	if not frappe.has_permission("Item Group", "read"):
		return []
	names = frappe.get_list(
		"Item Group",
		filters={"parent_item_group": ["is", "set"]},
		pluck="name",
		order_by="lft asc",
		limit=500,
	)
	return [{"value": name, "label": _(name)} for name in names]


def settings(config: dict) -> dict:
	return {key: value for key, value in (config or {}).items() if not key.startswith("_")}


def validate(operation: str, config: dict):
	"""A wrong setting is refused when the automation is saved, with a message the editor shows."""
	action_class = ACTION_CLASSES.get(operation)
	if action_class is None:
		return
	params = settings(config)
	try:
		action = action_class()
		action.validate(params, None)
		if operation in (EMAIL_TEMPLATE, DISCOUNT_CODE, CUSTOMER_GROUP):
			action.check_permission(params, None, frappe.session.user)
	except (frappe.ValidationError, frappe.PermissionError) as error:
		raise ValueError(cstr(error)) from error


def execute(operation: str, config: dict, context: dict, run_id: str, step_id: str) -> dict:
	"""Runs one step as the account that published the automation."""
	params = settings(config)
	try:
		record = record_of(context)
		if operation == PUBLISH_REVIEW:
			return publish_review(record)
		# The recovery email writes on the abandoned cart; the other steps only read the record they act on.
		frappe.has_permission(
			record.doctype, "write" if operation == RECOVERY else "read", doc=record, throw=True
		)
		if operation == STORE_EMAIL and (reason := skip_reason(params, record)):
			return {"status": "Skipped", "recipient": "", "subject": "", "detail": reason}
		if operation == FOLLOW_UP:
			return follow_up_steps.send(
				record,
				params,
				IN_QUEST,
				automation=cstr(frappe.db.get_value("Automation Record", run_id, "parent_record")),
				step=step_id,
				outputs=context.get("steps"),
			)
		return ACTION_CLASSES[operation]().execute(record, params, IN_QUEST)
	except (frappe.ValidationError, frappe.PermissionError) as error:
		# Quest reports a ValueError with its words; any other exception becomes "result uncertain".
		raise ValueError(cstr(error) or _("This step could not run.")) from error


def stop_reason(run: dict) -> str | None:
	"""Quest asks it before every step of every automation: why this run ends now, or None."""
	from commera.automation.quest_flows import event_of, steps_of, triggers_of

	definition = run.get("definition") or {}
	operations = {item.get("operation") for item in steps_of(definition)}
	if not operations.isdisjoint(TO_THE_SHOPPER) and is_of_a_closed_shop(run.get("input") or {}):
		return neo_closed_shop.WHY
	if operations.isdisjoint((CHOOSE_ORDERS, FOLLOW_UP)):
		return None
	if any(isinstance(output, dict) and output.get("in_scope") == 0 for output in run["outputs"].values()):
		return follow_ups.in_english("out_of_scope")
	trigger = run.get("input") or {}
	if FOLLOW_UP not in operations:
		return None
	if trigger.get("doctype") != STORE_EVENT_DOCTYPE or trigger.get("reference_doctype") != "Sales Order":
		return None
	if frappe.db.get_value("Automation Record", run.get("workflow_id"), "status") != "active":
		return follow_ups.in_english("off")
	name = trigger.get("reference_name")
	reason = follow_ups.why_ended(
		frappe.get_doc("Sales Order", name) if frappe.db.exists("Sales Order", name) else None,
		started_by=trigger.get("commerce_event"),
		starts_at_handover=any(event_of(item) == follow_ups.HANDED_OVER for item in triggers_of(definition)),
		outputs=run.get("outputs"),
	)
	return follow_ups.in_english(reason) if reason else None


def is_of_a_closed_shop(trigger: dict) -> bool:
	"""A cart left in a closed shop: its reminder starts again from the first step once the shop is open."""
	doctype, name = trigger.get("doctype"), trigger.get("name")
	if doctype != ABANDONED_CHECKOUT_DOCTYPE or not name or not frappe.db.exists(doctype, name):
		return False
	return neo_closed_shop.keep_back(frappe.get_doc(doctype, name))


def record_of(context: dict):
	"""The document the step acts on: the one a store event names, or the one that started the automation."""
	trigger = context.get("trigger") or {}
	doctype, name = trigger.get("doctype"), trigger.get("name")
	if doctype == STORE_EVENT_DOCTYPE:
		doctype, name = trigger.get("reference_doctype"), trigger.get("reference_name")
	if not doctype or not name:
		frappe.throw(
			_("This step needs a record: start the automation from a store event or from a document.")
		)
	return frappe.get_doc(doctype, name)


def skip_reason(params: dict, record) -> str | None:
	minimum = flt(params.get("minimum_total"))
	if minimum and flt(record.get("grand_total")) < minimum:
		return _("The order is below the amount chosen.")
	if cint(params.get("unless_ordered_since")) and record.doctype == "Sales Order" and ordered_since(record):
		return _("The shopper has ordered again.")
	if cint(params.get("only_while_open")) and record.doctype == "Quotation" and record.status != "Open":
		return _("The quote is no longer open.")
	return None


def ordered_since(order) -> bool:
	return bool(
		frappe.db.exists(
			"Sales Order",
			{
				"customer": order.customer,
				"docstatus": 1,
				"name": ("!=", order.name),
				"creation": (">", order.creation),
				EXCHANGE_FIELD: ("is", "not set"),
			},
		)
	)


def publish_review(review) -> dict:
	if review.doctype != "Product Review":
		frappe.throw(_("Only a product review can be published by this step."))
	frappe.has_permission("Product Review", "write", doc=review, throw=True)
	changed = not cint(review.is_published)
	if changed:
		review.is_published = 1
		review.save()
	return {"review": review.name, "changed": cint(changed)}
