# //// Neoffice — added file (no upstream equivalent)
"""What a takeover does not bring over, or leaves off until the merchant acts: foreseen before it, kept by it, and said on
Home until it is settled. Names and sums alone are kept: never a key, nor the words of an error."""

import frappe
from frappe import _
from frappe.utils import cstr, fmt_money

from commera.shipping import collected
from commera.webshop_catalog import former_notices, payment_methods, takeover

# Beside the journal, which holds the whole takeover and is too long to be read at each visit of Home.
RECORD = "Left behind"
ANALYTICS_SETTINGS = "Analytics Settings"
# What the old shop's lists open with when nobody chose: no choice is lost.
UNCHOSEN_SORT = "relevance"
NAMES_SHOWN = 5
# The method stays off: settled once it is on.
STAYS_OFF = frozenset(
	{
		"to_enter:api_keys",
		"to_enter:provider_account",
		"to_enter:mode_of_payment",
		"old_keys:controller_missing",
		"old_keys:several_accounts",
		"old_keys:keys_mismatch",
		"old_keys:commera_keys_unchecked",
		"failed",
	}
)
WEBHOOK, AUDIENCE = "to_enter:webhook_secret", "audience:resellers_only"
INVOICE, INSTALMENTS = "on_account", "instalments"
# The rules a merchant sets on the screen of the payments; the two others have no field there.
NO_PLACE = "no_place"
RULES_TO_SET = ("customer_groups", "terms", "minimum_age")
ASKS_THE_MERCHANT = frozenset(
	{*STAYS_OFF, WEBHOOK, AUDIENCE, *(f"{rule}:refused" for rule in RULES_TO_SET)}
	| {"free_shipping_from", "free_delivery", NO_PLACE, "measurement", "notice:goes_on"}
)
TABS = {
	"free_shipping_from": "shipping",
	"free_delivery": "shipping",
	NO_PLACE: "pickup",
	"measurement": "analytics",
}


def get_sentences() -> dict[str, str]:
	"""What the merchant reads for each code; {0} is the way to pay, or what the code is about."""
	enter_keys = _("{0} stays off until its keys are entered.")
	other_keys = _(
		"{0} stays off: the keys entered here may not be those of the former shop. Check them, then switch it on."
	)
	refused_keys = _("{0} stays off until its keys are entered: those of the former shop cannot be used.")
	no_equivalent = _("{0} has no equivalent here and does not come over.")
	return {
		"to_enter:api_keys": enter_keys,
		"to_enter:provider_account": _("{0} stays off until its account is connected."),
		"to_enter:mode_of_payment": _(
			"{0} stays off until you choose the bank account that receives the money."
		),
		WEBHOOK: _(
			"{0} does not tell the shop of each payment yet: open its settings to finish the connection."
		),
		"old_keys:controller_missing": refused_keys,
		"old_keys:several_accounts": refused_keys,
		"old_keys:keys_mismatch": refused_keys,
		"old_keys:commera_keys_unchecked": other_keys,
		"failed": _("{0} could not be brought over and stays off."),
		AUDIENCE: _(
			"{0}: no customer can pay this way, except a reseller, until you choose in its settings who may."
		),
		INSTALMENTS: _("{0}: paying in several instalments does not come over."),
		"name:refused": _("{0}: the name the former shop gave it could not be kept. Type it again."),
		"position:refused": _("{0}: its place in the former shop's list could not be kept."),
		"customer_groups:refused": _(
			"{0}: the former shop's customer groups could not be kept. Choose them again."
		),
		"terms:refused": _("{0}: the former shop's terms could not be kept. Choose them again."),
		"minimum_age:refused": _("{0}: the former shop's minimum age could not be kept. Enter it again."),
		"allowed_countries:refused": _("{0}: the former shop's list of countries could not be kept."),
		"installment_plans:refused": _("{0}: the former shop's instalment plans could not be kept."),
		"no_equivalent": no_equivalent,
		"not_offered:no_equivalent": no_equivalent,
		"tile_restriction": _(
			"{0}: the choice of cards and wallets made in the former shop does not come over."
		),
		"checkout_display": _("{0}: the text and logo given in the former shop do not come over."),
		"kept": _("{0} is already on here and keeps the settings it has here."),
		"payment_terms_template:no_equivalent": _("{0}: the former shop's payment terms do not come over."),
		"mode_of_payment:no_equivalent": _("{0}: the former shop's mode of payment does not come over."),
		"mode_of_payment:not_a_qr_mode": _(
			"{0}: the former shop's mode of payment cannot draw a QR-bill and does not come over."
		),
		"invoice_introduction_text:no_equivalent": _(
			"{0}: the former shop's introduction does not come over."
		),
		"guest_customer": _(
			"Each guest order gets a customer of its own, no longer the shared customer {0}."
		),
		"default_product_sort": _("The order the former shop's product lists opened in does not come over."),
		"filters": _("These filters of the product lists do not come over: {0}."),
		"free_shipping_from": _(
			"The former shop promised free delivery from {0} and no delivery rule gives it. Set this amount on one of them."
		),
		"free_delivery": _(
			"{0} costs nothing and is offered as a delivery. Say in its settings whether the order is sent, or collected in store."
		),
		NO_PLACE: _(
			"Your orders are only collected in store, and no place takes your buyers: nobody can order. Open a pickup location."
		),
		"measurement": _("Google Analytics does not take the identifier {0}. Enter one that starts with G-."),
		"manufacturer_variants": _(
			"Not brought over, because their variants are based on manufacturers: {0}."
		),
		"too_many_attributes": _("Not brought over, because they have too many options: {0}."),
		"not_for_sale": _("Not brought over, because an article is disabled or not for sale: {0}."),
		"not_new": _("Not brought over, because the shop cannot show their condition: {0}."),
		"no_variants": _("Not brought over, because none of their variants is online: {0}."),
		"codes": _(
			"These discount codes stop working: {0}. Create the discounts again in the shop, with other codes."
		),
		"reviews": _(
			"Reviews not brought over, because their stars, their product, or their author is missing: {0}."
		),
		"notice:stops": _("Your email “{0}” stops: the shop sends its own confirmation."),
		"notice:goes_on": _(
			"Your email “{0}” goes on, because it does not go to the buyers of the shop alone: they may receive two confirmations."
		),
	}


def get_code(name: str, value: str) -> str:
	"""`refused` and `failed` come with the words of an error, which are never said."""
	if name == "failed":
		return name
	if value.startswith("refused"):
		value = "refused"
	return f"{name}:{value}" if name else value


# From the report of a run, or of what a run would do, to what is kept.


def get_notes(report: dict) -> dict[str, list[dict]]:
	readers = {
		"payments": read_payments,
		"settings": read_settings,
		"shipping": read_shipping,
		"products": read_products,
		"codes": read_codes,
		"reviews": read_reviews,
		"notices": read_notices,
	}
	return {step: read(report[step]) for step, read in readers.items() if step in report}


def read_payments(report: dict) -> list[dict]:
	rows = payment_methods.get_old_rows()
	methods = {
		row["account"] or payment_methods.name_of(row): payment_methods.get_method(row) for row in rows
	}
	notes = [
		{"code": get_code("to_enter", code), "method": method}
		for method, codes in report["to_enter"].items()
		for code in codes
	]
	for key, codes in report["not_carried"].items():
		method, _colon, name = key.partition(":")
		if not (name and method in payment_methods.LABELS):
			method, name = methods.get(key), ""
		about = {"method": method} if method else {"name": key}
		notes += [{"code": get_code(name, code), **about} for code in codes]
	if any(row["settings"] == payment_methods.OLD_INVOICE for row in rows) and was_paid_in_instalments():
		notes.append({"code": INSTALMENTS, "method": INVOICE})
	notes += [{"code": "kept", "method": method} for method in report.get("kept", [])]
	# Why its former keys cannot be used already says that Stripe waits for them.
	explained = {note.get("method") for note in notes if note["code"].startswith("old_keys:")}
	notes = [note for note in notes if note["code"] != "to_enter:api_keys" or note["method"] not in explained]
	return [note for place, note in enumerate(notes) if note not in notes[:place]]


def was_paid_in_instalments() -> bool:
	"""Whether the former shop let an invoice be paid in several parts. Its plans come over with the settings, and the new
	checkout does not offer them."""
	plans = payment_methods.get_invoice_rules()[0].get("installment_plans", [])
	templates = {plan["payment_terms_template"] for plan in plans if plan["payment_terms_template"]}
	return any(
		frappe.db.count("Payment Terms Template Detail", {"parent": template}) > 1 for template in templates
	)


def read_settings(report: dict) -> list[dict]:
	left, notes = report.get("not_carried") or {}, []
	if guest := left.get("guest_customer"):
		notes.append({"code": "guest_customer", "name": guest})
	if left.get("default_product_sort", UNCHOSEN_SORT) != UNCHOSEN_SORT:
		notes.append({"code": "default_product_sort"})
	if filters := [*map(get_label, left.get("filter_fields", [])), *left.get("filter_attributes", [])]:
		notes.append({"code": "filters", "names": filters})
	if measurement := (report.get("analytics") or {}).get("not_carried"):
		notes.append({"code": "measurement", "name": measurement})
	return notes


def get_label(fieldname: str) -> str:
	for doctype in (takeover.ITEM, "Item"):
		field = (
			frappe.get_meta(doctype).get_field(fieldname) if frappe.db.exists("DocType", doctype) else None
		)
		if field and field.label:
			return field.label
	return frappe.unscrub(fieldname)


def read_shipping(report: dict) -> list[dict]:
	promised = (report.get("not_carried") or {}).get("free_shipping_from")
	notes = [{"code": "free_shipping_from", "amount": promised}] if promised else []
	return notes + [{"code": "free_delivery", "name": option} for option in report.get("unsaid", [])]


def read_products(report: dict) -> list[dict]:
	by_reason: dict[str, list[str]] = {}
	for product, reasons in report["left_out"].items():
		# A product without a price comes over, on request: another reason holds this one back.
		reason = next((each for each in reasons if each != "no_public_price"), reasons[0])
		by_reason.setdefault(reason, []).append(product)
	return [{"code": reason, "products": products} for reason, products in by_reason.items()]


def read_codes(report: dict) -> list[dict]:
	codes = list(report["not_taken"])
	return [{"code": "codes", "codes": codes}] if codes else []


def read_reviews(report: dict) -> list[dict]:
	return [{"code": "reviews", "name": report["left_out"]}] if report["left_out"] else []


def read_notices(report: dict) -> list[dict]:
	return [{"code": f"notice:{what}", "name": name} for what, names in report.items() for name in names]


def foresee() -> dict:
	"""The report of a takeover started now, read only; what an unfinished one already did to the payments is what it said."""
	from commera.shipping.rule_services import get_rules_to_offer
	from commera.webshop_catalog import coupons, migration

	done = migration.get_journal().get(payment_methods.STEP, {})
	webshop = migration.get_webshop_settings()
	promised = migration.get_promise_no_rule_keeps(webshop, [rule.name for rule in get_rules_to_offer()])
	return {
		"payments": {**done["named"], "kept": done.get("kept", [])}
		if done.get("named")
		else payment_methods.foresee_payments(),
		"settings": {
			"not_carried": migration.get_settings_not_carried(webshop),
			"analytics": {"not_carried": migration.get_dead_measurement()},
		},
		"shipping": {"not_carried": {"free_shipping_from": promised}},
		"products": {"left_out": migration.get_included_products()[1]},
		"codes": {"not_taken": coupons.find_not_taken()},
		"notices": former_notices.read_notices(),
	}


# What is kept, step by step: a step played again says its own part again.


def read_kept() -> dict[str, list[dict]]:
	from commera.webshop_catalog import migration

	raw = frappe.db.get_value(migration.JOURNAL, RECORD, "journal") if migration.has_journal() else None
	return frappe.parse_json(raw) if raw else {}


def write_kept(notes: dict) -> None:
	from commera.webshop_catalog import migration

	if not migration.has_journal():
		return
	if not frappe.db.exists(migration.JOURNAL, RECORD):
		record = frappe.get_doc({"doctype": migration.JOURNAL, "name": RECORD})
		record.insert(ignore_permissions=True, ignore_if_duplicate=True)
	frappe.db.set_value(migration.JOURNAL, RECORD, "journal", frappe.as_json(notes))


def keep(report: dict) -> None:
	"""After a takeover that went to its end: a list that cannot be kept is no reason to say that it stopped."""
	try:
		write_kept({**read_kept(), **get_notes(report)})
	except Exception:
		frappe.log_error("What a takeover left behind could not be kept")


def forget(steps=None) -> None:
	kept = read_kept()
	if kept:
		write_kept({step: notes for step, notes in kept.items() if steps and step not in steps})


# What the merchant reads.


def get_lines() -> list[dict]:
	"""What Home still says of a takeover: a line leaves once it is settled. Home opens without it if it cannot be read."""
	try:
		notes = [note for step in read_kept().values() for note in step]
		left = [left for note in notes if (left := get_what_is_left(note))]
		return describe(([{"code": NO_PLACE}] if collected.has_no_place() else []) + left)
	except Exception:
		frappe.log_error("What a takeover left behind could not be read")
		return []


def get_foreseen_lines() -> list[dict]:
	notes = [note for notes in get_notes(foresee()).values() for note in notes]
	# Who may pay on account is kept when it is already chosen here: nobody is stopped then.
	return describe([note for note in notes if note["code"] != AUDIENCE or not has_customers(note["method"])])


def get_what_is_left(note: dict) -> dict | None:
	"""The note with what the merchant has still to settle; None when nothing of it is left."""
	code, method = note["code"], note.get("method")
	rule, _colon, value = code.partition(":")
	if code in STAYS_OFF:
		return None if is_on(method) else note
	if code == "kept":
		return note if is_on(method) else None
	if code == "notice:stops":
		return None if former_notices.is_on(note["name"]) else note
	if code == "notice:goes_on":
		return note if note["name"] in former_notices.read_notices()["goes_on"] else None
	if code == WEBHOOK:
		return note if is_on(method) and not has_webhook_secret(method) else None
	if code == AUDIENCE:
		return note if is_on(method) and not has_customers(method) else None
	if value == "refused":
		return None if get_rules(method).get(rule) else note
	if code == "free_shipping_from":
		from commera.webshop_catalog import migration

		return note if migration.get_promise_no_rule_keeps({code: note["amount"]}) else None
	if code == "free_delivery":
		return note if note["name"] in collected.get_unsaid() else None
	if code == "measurement":
		return None if frappe.db.get_single_value(ANALYTICS_SETTINGS, "ga4_measurement_id") else note
	if codes := note.get("codes"):
		from commera.webshop_catalog.coupons import get_codes_of_others  # it loads the discounts

		live = get_codes_of_others()
		codes = [code for code in codes if code in live]
		return {**note, "codes": codes} if codes else None
	if products := note.get("products"):
		pages = {"item_style": ["in", products]}
		shown = set(frappe.get_all(takeover.PAGE, filters=pages, pluck="item_style", distinct=True))
		held = set(frappe.get_all("Item", filters={"name": ["in", products]}, pluck="name")) - shown
		products = [product for product in products if product in held]
		return {**note, "products": products} if products else None
	return note


def is_on(method: str) -> bool:
	return bool(
		frappe.db.get_value(payment_methods.PROFILE_DOCTYPE, payment_methods.LABELS[method], "enabled")
	)


def has_webhook_secret(method: str) -> bool:
	"""Whether one is typed, or none is needed: a password reads as stars here, and is never opened."""
	settings = payment_methods.read_method(method)
	return bool(settings and payment_methods.hears_of_payments(settings))


def has_customers(method: str) -> bool:
	return bool(get_rules(method).get("customer_groups"))


def get_rules(method: str) -> dict:
	from commera.commera_b2b.method_rules import read_method_rules

	settings = payment_methods.read_method(method)
	return read_method_rules(settings.doctype) if settings else {}


def describe(notes: list[dict]) -> list[dict]:
	"""Each note as a sentence, whether it asks for something, and where that is done."""
	from commera.api.admin.payments import OFFLINE_SLUGS

	sentences, is_manager = get_sentences(), "System Manager" in frappe.get_roles()
	lines = []
	for note in notes:
		code, method = note["code"], note.get("method")
		about = get_name(note)
		sentence = sentences.get(code) or _("{0} needs a look in its settings.")
		asks = code in ASKS_THE_MERCHANT or code not in sentences
		# The keys and the switch of a provider are the system manager's (payments.save_payment_integration).
		is_managers = (code in STAYS_OFF or code == WEBHOOK) and method not in OFFLINE_SLUGS
		lines.append(
			{
				"key": f"{code}:{method or cstr(note.get('name'))}",
				"text": sentence.format(about),
				"to_do": asks,
				"tab": TABS.get(code) or ("payments" if method else None),
				"method": method,
				"needs_keys": is_managers,
				# The e-mails a site wrote itself have no screen of the shop: they are changed in the ERP.
				"can_settle": asks and (is_manager or not is_managers) and code != "notice:goes_on",
			}
		)
	return lines


def get_name(note: dict) -> str:
	if method := note.get("method"):
		return _(payment_methods.LABELS[method])
	if amount := note.get("amount"):
		from commera.platform.store_config import get_store_currency

		return fmt_money(amount, currency=get_store_currency())
	if products := note.get("products"):
		shown = products[:NAMES_SHOWN]
		titles = dict(
			frappe.get_all(
				"Item", filters={"name": ["in", shown]}, fields=["name", "item_name"], as_list=True
			)
		)
		return name_some([titles.get(product) or product for product in shown], len(products))
	if codes := note.get("codes"):
		return name_some(codes[:NAMES_SHOWN], len(codes))
	if names := note.get("names"):
		return ", ".join(_(name) for name in names)
	return cstr(note.get("name"))


def name_some(shown: list[str], count: int) -> str:
	named, others = ", ".join(shown), count - len(shown)
	return _("{0}, and {1} more").format(named, others) if others else named
