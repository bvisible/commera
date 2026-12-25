# //// Neoffice — added file (no upstream equivalent)
"""The Automations screen and the abandoned cart reminder where Quest runs the shop (engine.py), from its workflows.
Who may see, publish and delete a workflow stays Quest's rule: its publisher and the site's administrator."""

import json
from datetime import UTC, datetime

import frappe
from frappe import _
from frappe.utils import cint, cstr, get_datetime_str

from commera.abandoned_checkout import neo_closed_shop
from commera.abandoned_checkout.recovery import AUDIENCE_SUBSCRIBERS, VALID_AUDIENCES
from commera.abandoned_checkout.tracker import ABANDONED_CHECKOUT_DOCTYPE
from commera.automation import follow_ups
from commera.automation.engine import quest_is_installed
from commera.automation.events import FOLLOW_UP_EVENT
from commera.automation.follow_ups import CHOOSE_ORDERS, FOLLOW_UP
from commera.automation.quest_nodes import (
	PUBLISH_REVIEW,
	QUOTE_REMINDER,
	RECOVERY,
	STORE_EMAIL,
	STORE_EVENT_DOCTYPE,
)
from commera.automation.reference_flows import ALLOWED_DELAY_HOURS, DEFAULT_DELAY_HOURS
from commera.automation.templates import TEMPLATES_BY_ID, list_automation_templates

RECOVERY_TRIGGER = "commera_abandoned_cart"
DAY = 24 * 60
# A box ticked, as the editor writes it: it shows no choice at all for `True`.
YES = 1
# Why a waiting reminder ended: kept in the run as written, said in the reader's language by `runs`.
WAIT_ENDED = "The checkout no longer waits for its reminder."
WAIT_ENDED_BY_ORDER = "An order was placed."

# The words of Quest's run states in the ones the dashboard shows and translates.
RUN_STATUS = {
	"queued": "Waiting",
	"running": "Running",
	"waiting": "Waiting",
	"succeeded": "Success",
	"failed": "Failed",
	"needs_attention": "Failed",
	"canceled": "Cancelled",
}
# What an email step answers when it wrote to nobody.
KEPT_BACK = ("Skipped", "Suppressed")


def available() -> bool:
	"""Quest is installed and this account may open its editor."""
	if not quest_is_installed():
		return False
	from quest_automations.api import has_access

	return has_access()


def require_available():
	if not available():
		frappe.throw(
			_("Automations need the Automations app and the role that opens it."), frappe.PermissionError
		)


def get_store():
	from quest_automations.store import Store

	return Store()


def may_manage(row: dict) -> bool:
	from quest_automations.access import may_manage

	return may_manage(row)


def take_over_question(row: dict | None) -> str | None:
	"""What Quest asks before this account publishes a workflow of somebody else, which then runs with this account's rights."""
	from quest_automations.access import take_over_warning

	return take_over_warning(row) if row and may_manage(row) else None


def require_manage(row: dict):
	from quest_automations.access import require_manage

	require_manage(row)


def steps_of(definition: dict) -> list[dict]:
	found = []
	for item in definition.get("steps") or []:
		found.append(item)
		for branch in item.get("branches") or []:
			found.extend(branch.get("steps") or [])
		found.extend(item.get("elseSteps") or [])
	return found


def triggers_of(definition: dict) -> list[dict]:
	return definition.get("triggers") or ([definition["trigger"]] if definition.get("trigger") else [])


def is_shop_flow(definition: dict) -> bool:
	"""A workflow about the shop: it starts on one of the shop's documents, or runs one of Commera's steps."""
	for trigger in triggers_of(definition):
		if trigger.get("doctype") in (STORE_EVENT_DOCTYPE, ABANDONED_CHECKOUT_DOCTYPE):
			return True
		if cstr(trigger.get("id")).startswith("commera_"):
			return True
	return any(cstr(item.get("operation")).startswith("commera_") for item in steps_of(definition))


def workflows_without_their_runs() -> list[dict]:
	"""`Store.list` reads up to a hundred runs of each workflow: too much for what a customer's record asks when it opens."""
	from quest_automations.store import load, names

	return [load(name) for name in names("Workflow", limit=0)]


def shop_workflows() -> list[dict]:
	require_available()
	return [row for row in get_store().list() if is_shop_flow(row.get("draft") or {})]


def event_of(trigger: dict) -> str:
	if trigger.get("doctype") != STORE_EVENT_DOCTYPE:
		return ""
	condition = trigger.get("condition") or {}
	return cstr(condition.get("value")) if condition.get("field") == "commerce_event" else ""


def local_time(seconds) -> str | None:
	if not seconds:
		return None
	from frappe.utils.data import convert_utc_to_system_timezone

	utc = datetime.fromtimestamp(float(seconds), tz=UTC).replace(tzinfo=None)
	return get_datetime_str(convert_utc_to_system_timezone(utc).replace(tzinfo=None))


# The words of the list for a store event whose name is another record's there (automation/events.py).
EVENT_NAMES = {follow_ups.PLACED: "commera.store_order_placed"}


def describe(triggers: list[dict]) -> dict:
	"""The triggers in the words of the list: the record they are about, and when the automation starts."""
	trigger = next(iter(triggers), {})
	event = event_of(trigger)
	if event:
		both = {follow_ups.PLACED, follow_ups.HANDED_OVER} <= {event_of(item) for item in triggers}
		return {
			"document_type": "Sales Order",
			"trigger_type": "Custom Event",
			"custom_event": FOLLOW_UP_EVENT if both else EVENT_NAMES.get(event, f"commera.{event}"),
		}
	kind = {"after_insert": "Doc Created", "on_submit": "Doc Submitted", "on_update": "Doc Updated"}
	return {
		"document_type": cstr(trigger.get("doctype")),
		"trigger_type": kind.get(
			trigger.get("event"), "Scheduled" if trigger.get("kind") == "schedule" else ""
		),
		"custom_event": "",
	}


def rows() -> list[dict]:
	"""The shop's workflows in the shape `get_automations` gives. Somebody else's shows its name and its state."""
	store = get_store()
	found = []
	for row in shop_workflows():
		definition = row.get("draft") or {}
		trigger = next(iter(triggers_of(definition)), {})
		updated = local_time(row.get("updated"))
		entry = {
			"name": row["id"],
			"title": cstr(definition.get("name")) or row["id"],
			**describe(triggers_of(definition)),
			"trigger_field": "status" if trigger.get("changedFields") else "",
			"enabled": row.get("status") == "active",
			"disabled_reason": None,
			"modified": updated,
			"creation": updated,
			"step_count": len(steps_of(definition)),
			"run_count": 0,
			"failed_count": 0,
			"last_run_at": None,
			"last_run_status": None,
			"is_abandoned_checkout_default": trigger.get("id") == RECOVERY_TRIGGER,
			"ask_before_publishing": take_over_question(row),
		}
		if may_manage(row):
			runs = sorted(store.runs(row["id"]), key=lambda run: run.get("created") or 0, reverse=True)
			entry["run_count"] = len(runs)
			entry["failed_count"] = sum(1 for run in runs if status_of(run) == "Failed")
			if runs:
				entry["last_run_at"] = local_time(runs[0].get("created"))
				entry["last_run_status"] = status_of(runs[0])
		found.append(entry)
	return found


def get_workflow(name: str) -> dict:
	require_available()
	row = get_store().workflow(cstr(name))
	if not is_shop_flow(row.get("draft") or {}):
		frappe.throw(_("Unknown automation: {0}").format(name), frappe.DoesNotExistError)
	require_manage(row)
	return row


def set_enabled(name: str, enabled: bool, take_over: bool = False) -> dict:
	row = get_workflow(name)
	store = get_store()
	if enabled:
		publish(store, row, take_over)
	else:
		store.pause(row["id"])
	return next(entry for entry in rows() if entry["name"] == row["id"])


def publish(store, row: dict, take_over: bool = False):
	"""`take_over`: the person answered yes to `take_over_question`. Without it Quest refuses, with that question."""
	from quest_automations.core.definition import DefinitionError

	try:
		store.publish(row["id"], row["revision"], take_over)
	except DefinitionError as error:
		frappe.throw(cstr(error))


def delete(name: str) -> dict:
	row = get_workflow(name)
	if get_store().runs(row["id"]):
		frappe.throw(
			_("This automation has run history and cannot be deleted. Disable it instead."),
			frappe.LinkExistsError,
		)
	get_store().delete(row["id"], row["revision"])
	return {"name": row["id"]}


def runs(name: str, start: int, page_length: int) -> dict:
	row = get_workflow(name)
	found = sorted(get_store().runs(row["id"]), key=lambda run: run.get("created") or 0, reverse=True)
	page = []
	reasons = {
		WAIT_ENDED: _("The checkout no longer waits for its reminder."),
		WAIT_ENDED_BY_ORDER: _("An order was placed."),
		neo_closed_shop.WHY: neo_closed_shop.say_why(),
		**{follow_ups.in_english(reason): said for reason, said in follow_ups.reasons().items()},
	}
	for run in found[start : start + page_length]:
		payload = run.get("input") or {}
		done = run.get("status") in ("succeeded", "failed", "needs_attention", "canceled")
		page.append(
			{
				"name": run["id"],
				"status": status_of(run),
				"reference_doctype": payload.get("reference_doctype") or payload.get("doctype"),
				"reference_name": payload.get("reference_name") or payload.get("name"),
				"started_at": local_time(run.get("created")),
				"ended_at": local_time(run.get("claimed_at")) if done else None,
				"error_summary": reasons.get(run.get("error"), run.get("error")) or why_kept_back(run),
				"creation": local_time(run.get("created")),
			}
		)
	return {"automation": row["id"], "runs": page, "total": len(found)}


def status_of(run: dict) -> str:
	"""A run that ended without writing to anybody, though an email was due, is « Skipped », not a success."""
	status = RUN_STATUS.get(run.get("status"), run.get("status"))
	answers = [output.get("status") for output in outputs_of(run)]
	if status == "Success" and "Sent" not in answers and any(answer in KEPT_BACK for answer in answers):
		return "Skipped"
	return status


def why_kept_back(run: dict) -> str | None:
	"""Why emails of this run did not leave. The steps keep their reasons in English, the language of the worker."""
	reasons = []
	for output in outputs_of(run):
		if output.get("status") in KEPT_BACK:
			detail = cstr(output.get("suppression_reason") or output.get("detail"))
			reason = _(detail) if _(detail) != detail else _(detail.removeprefix("Skipped: "))
			reasons.append(reason[:1].upper() + reason[1:])
	return " · ".join(dict.fromkeys(reasons)) or None


def outputs_of(run: dict) -> list[dict]:
	return [output for output in (run.get("outputs") or {}).values() if isinstance(output, dict)]


# Starter templates. Their ids, names and descriptions are upstream's (templates.py); the definitions are Quest's.


def on_store_event(event: str) -> dict:
	return {
		"id": f"commera_{event}",
		"kind": "document_event",
		"doctype": STORE_EVENT_DOCTYPE,
		"event": "after_insert",
		"condition": {"field": "commerce_event", "operator": "is", "value": event},
	}


def wait(minutes: int, *, again: bool = False) -> dict:
	"""`again`: the days are added to those of the wait before, and the step says so."""
	label = _("Wait again") if again else _("Wait")
	return {"kind": "wait", "label": label, "durationMinutes": cint(minutes)}


def action(label: str, operation: str, config: dict | None = None) -> dict:
	return {"kind": "erpnext", "label": label, "operation": operation, "configJson": json.dumps(config or {})}


def alert(label: str, to: str, subject: str, body: str) -> dict:
	return {"kind": "send_email", "label": label, "to": to, "subject": subject, "body": body}


def store_email(**config) -> dict:
	return action(_("Send store email"), STORE_EMAIL, config)


def follow_up(email: str, **config) -> dict:
	return action(_("Send follow-up email"), FOLLOW_UP, {**follow_ups.texts()[email], **config})


def after_an_order(*steps: dict) -> tuple[list[dict], list]:
	"""It starts at the order, and again at the handover, which the first run then leaves the rest to (follow_ups.py)."""
	triggers = [on_store_event(follow_ups.PLACED), on_store_event(follow_ups.HANDED_OVER)]
	return triggers, [action(_("Choose the orders"), CHOOSE_ORDERS), *steps]


def follow_up_7_14_21(user: str) -> tuple[list[dict], list]:
	return after_an_order(
		wait(7 * DAY),
		follow_up("check_in"),
		wait(7 * DAY, again=True),
		follow_up("review", asks_for_review=YES),
		wait(7 * DAY, again=True),
		follow_up("go_with", button_url="/products", unless_ordered_since=YES),
	)


def follow_up_30_60_90(user: str) -> tuple[list[dict], list]:
	return after_an_order(
		wait(30 * DAY),
		follow_up("still_happy", unless_ordered_since=YES),
		wait(30 * DAY, again=True),
		follow_up("next_time", button_url="/products", unless_ordered_since=YES),
		wait(30 * DAY, again=True),
		follow_up("been_a_while", button_url="/products", unless_ordered_since=YES),
	)


def restock_reminder(user: str) -> tuple[list[dict], list]:
	return after_an_order(wait(30 * DAY), follow_up("restock", only_to_buy_again=YES))


def post_delivery_review(user: str) -> tuple[dict, list]:
	return on_store_event(follow_ups.HANDED_OVER), [wait(5 * DAY), follow_up("review", asks_for_review=YES)]


def win_back(user: str) -> tuple[dict, list]:
	return on_store_event("order_delivered"), [
		wait(60 * DAY),
		store_email(
			subject=_("We miss you, see what is new"),
			heading=_("It has been a while"),
			message=_(
				"We have added new arrivals since your last order. Stop by the store anytime to see what is new."
			),
			button_label=_("Browse new arrivals"),
			button_url="/products",
			audience=AUDIENCE_SUBSCRIBERS,
			unless_ordered_since=YES,
		),
	]


def high_value_order(user: str) -> tuple[dict, list]:
	order = "{{ trigger.reference_name }}"
	return on_store_event("order_paid"), [
		store_email(
			subject=_("High-value order paid: {0}").format(order),
			message=_("The order {0} was paid.").format(order),
			recipient_email=user,
			minimum_total=500,
		)
	]


def low_rating_review(user: str) -> tuple[dict, list]:
	trigger = {
		"id": "commera_low_rating_review",
		"kind": "document_event",
		"doctype": "Product Review",
		"event": "after_insert",
		"condition": {
			"match": "any",
			"field": "rating",
			"operator": "is",
			"value": "1",
			"conditions": [{"field": "rating", "operator": "is", "value": "2"}],
		},
	}
	return trigger, [
		alert(
			_("Tell me"),
			user,
			_("A product review rated {0} out of 5 needs attention").format("{{ trigger.rating }}"),
			_("A review rated {0} out of 5 was sent about {1}.").format(
				"{{ trigger.rating }}", "{{ trigger.variant }}"
			),
		)
	]


def auto_publish_review(user: str) -> tuple[dict, list]:
	trigger = {
		"id": "commera_five_star_review",
		"kind": "document_event",
		"doctype": "Product Review",
		"event": "after_insert",
		"condition": {
			"match": "all",
			"field": "rating",
			"operator": "is",
			"value": "5",
			"conditions": [{"field": "verified_purchase", "operator": "is", "value": "1"}],
		},
	}
	return trigger, [action(_("Publish the review"), PUBLISH_REVIEW)]


def quote_follow_up(user: str) -> tuple[dict, list]:
	quote = "{{ trigger.name }}"
	trigger = {
		"id": "commera_quote_submitted",
		"kind": "document_event",
		"doctype": "Quotation",
		"event": "on_submit",
		"condition": {
			"match": "all",
			"field": "status",
			"operator": "is",
			"value": "Open",
			# The ERP's own quotations are submitted too: only the ones the shop sent start this.
			"conditions": [
				{"field": "commera_is_b2b_quote", "operator": "is", "value": "1"},
				{"field": "commera_b2b_quote_status", "operator": "is", "value": "Quoted"},
			],
		},
	}
	return trigger, [
		wait(3 * DAY),
		# The step itself looks again, when it is about to write: ordered, paid, expired, revised, access withdrawn.
		action(
			_("Send quote reminder"),
			QUOTE_REMINDER,
			{
				"subject": _("Following up on your quote {0}").format(quote),
				"heading": _("Your quote is still waiting"),
				"message": _(
					"We are checking in on your quote {0}. Reply anytime if you need changes or are ready to place your order."
				).format(quote),
			},
		),
	]


BUILDERS = {
	"post_delivery_review": post_delivery_review,
	"win_back_60d": win_back,
	"high_value_order_alert": high_value_order,
	"low_rating_review_alert": low_rating_review,
	"auto_publish_five_star": auto_publish_review,
	"b2b_quote_followup": quote_follow_up,
	"follow_up_7_14_21": follow_up_7_14_21,
	"follow_up_30_60_90": follow_up_30_60_90,
	"restock_reminder": restock_reminder,
}


def definition(title: str, trigger: dict | list[dict], steps: list) -> dict:
	triggers = trigger if isinstance(trigger, list) else [trigger]
	return {"schemaVersion": 2, "name": title, "triggers": triggers, "steps": steps}


def templates() -> list[dict]:
	require_available()
	return [entry for entry in list_automation_templates() if entry["id"] in BUILDERS]


def create_from_template(template_id: str) -> dict:
	"""A new workflow from a starter template, left as a draft: it starts nothing until it is published."""
	require_available()
	template_id = cstr(template_id).strip()
	builder = BUILDERS.get(template_id)
	if not builder:
		frappe.throw(_("Unknown automation template: {0}").format(template_id))
	title = unique_title(_(TEMPLATES_BY_ID[template_id]["title"]))
	trigger, steps = builder(frappe.session.user)
	row = get_store().save(definition(title, trigger, steps))
	return {"name": row["id"], "title": title}


def unique_title(title: str) -> str:
	used = {cstr((row.get("draft") or {}).get("name")) for row in get_store().list()}
	if title not in used:
		return title
	suffix = 2
	while f"{title} ({suffix})" in used:
		suffix += 1
	return f"{title} ({suffix})"


# The abandoned cart reminder, which the checkout settings switch on and off.


def recovery_definition(delay_hours: int, audience: str) -> dict:
	trigger = {
		"id": RECOVERY_TRIGGER,
		"kind": "document_event",
		"doctype": ABANDONED_CHECKOUT_DOCTYPE,
		"event": "on_update",
		"condition": {"field": "status", "operator": "is", "value": "Abandoned"},
		"changedFields": ["status"],
	}
	# No wait for "an order was placed": the email step looks for the order itself, when it is about to write.
	steps = [
		wait(cint(delay_hours) * 60),
		action(_("Send the abandoned cart email"), RECOVERY, {"audience": audience}),
	]
	return definition(_("Abandoned cart reminder"), trigger, steps)


def recovery_row() -> dict | None:
	require_available()
	for row in get_store().list():
		if any(t.get("id") == RECOVERY_TRIGGER for t in triggers_of(row.get("draft") or {})):
			return row
	return None


def recovery_parameters(row: dict) -> tuple[int, str, bool]:
	"""(delay in hours, audience, whether somebody changed the steps in the editor)."""
	steps = (row.get("draft") or {}).get("steps") or []
	standard = len(steps) == 2 and steps[0].get("kind") == "wait" and steps[1].get("operation") == RECOVERY
	if not standard:
		return DEFAULT_DELAY_HOURS, AUDIENCE_SUBSCRIBERS, True
	config = frappe.parse_json(steps[1].get("configJson") or "{}")
	return cint(steps[0].get("durationMinutes")) // 60, config.get("audience") or AUDIENCE_SUBSCRIBERS, False


def recovery_config() -> dict:
	row = recovery_row()
	delay_hours, audience, customized = (
		recovery_parameters(row) if row else (DEFAULT_DELAY_HOURS, AUDIENCE_SUBSCRIBERS, False)
	)
	return {
		"flow_name": row["id"] if row else None,
		"enabled": bool(row and row.get("status") == "active"),
		"delay_hours": delay_hours,
		"audience": audience,
		"is_customized": customized,
		"disabled_reason": None,
		"ask_before_publishing": take_over_question(row),
	}


def save_recovery(enabled=None, delay_hours=None, audience=None, take_over: bool = False) -> dict:
	row = recovery_row()
	if row:
		require_manage(row)
	current_delay, current_audience, customized = (
		recovery_parameters(row) if row else (DEFAULT_DELAY_HOURS, AUDIENCE_SUBSCRIBERS, False)
	)
	if delay_hours is not None and cint(delay_hours) not in ALLOWED_DELAY_HOURS:
		frappe.throw(_("Choose a recovery delay of 1, 6, 10, or 24 hours."))
	if audience is not None and audience not in VALID_AUDIENCES:
		frappe.throw(_("Choose Email Subscribers or Anyone."))
	if customized and delay_hours is not None:
		frappe.throw(_("This automation was changed in the editor. Edit its delay there."))
	if customized and audience is not None:
		frappe.throw(_("This automation was changed in the editor. Edit its audience there."))

	store = get_store()
	was_active = bool(row and row.get("status") == "active")
	wanted = was_active if enabled is None else bool(cint(enabled))
	changed = delay_hours is not None or audience is not None
	if not row or changed:
		new = recovery_definition(
			current_delay if delay_hours is None else cint(delay_hours),
			current_audience if audience is None else audience,
		)
		row = store.save(new, row["id"], row["revision"]) if row else store.save(new)
	if wanted and (changed or not was_active):
		publish(store, row, take_over)
	elif not wanted and was_active:
		store.pause(row["id"])
	return recovery_config()


def cancel_waiting_runs(checkout_name: str, by_order: bool = False) -> int:
	"""End the Quest runs that wait to remind this checkout: the shopper came back, ordered, or it expired.

	Frappe 16's engine has events for it, Quest has none: the tracker calls this, and without Quest nothing is done.
	"""
	if not quest_is_installed():
		return 0
	from quest_automations.store import Store, load, names

	store = Store()
	ended = 0
	waiting = {"status": ["in", ["queued", "waiting"]], "payload": ["like", f"%{checkout_name}%"]}
	for run_name in names("Run", waiting, limit=0):
		payload = load(run_name).get("input") or {}
		if payload.get("doctype") != ABANDONED_CHECKOUT_DOCTYPE or payload.get("name") != checkout_name:
			continue
		store.cancel(run_name, WAIT_ENDED_BY_ORDER if by_order else WAIT_ENDED)
		ended += 1
	return ended
