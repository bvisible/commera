# //// Neoffice — added file (no upstream equivalent). The "payments" step of the webshop migration.
"""The old shop's ways to pay become Commera's, each switched on with what the old shop set on it.
Stripe's keys stay in Neoffice, where the shop reads them; what cannot come over is named."""

import frappe
from frappe.utils.data import cint, cstr
from frappe.utils.password import get_decrypted_password, remove_encrypted_password

from commera.commera_swiss_payments.gateway import has_payments

STEP = "payments"
OLD_ROWS = "Webshop Payment Method"
OLD_INVOICE = "WebshopSI Settings"
OLD_STRIPE = "Stripe Settings"
OLD_WALLEE = "Wallee Settings"
# In the journal of the takeover: the Wallee account whose card is typed on the checkout since this shop opened.
DRAWN_IN_THE_PAGE = "wallee_drawn_in_the_page"
PROFILE_DOCTYPE = "Payment Gateway Profile"
PROVIDER_CHANNELS = "Provider Channel Settings"
TRANSFER = "transfer_before_shipping"
# Each needs an account of its provider in the Payments app.
CHANNELS = ("twint", "wallee", "payrexx")
SHORTEST_KEY = 12
# The profile of each method, which is also the name the merchant reads.
LABELS = {
	"stripe": "Stripe",
	"paypal": "PayPal",
	"payrexx": "Payrexx",
	"wallee": "Wallee",
	"twint": "TWINT",
	TRANSFER: "Transfer Before Shipping",
	"on_account": "On Account",
}
# An old way to pay is found by how its row moves the money, then by its gateway's settings, then by its name.
SETTLEMENTS = {"Transfer before shipping": "transfer_before_shipping", "On account": "on_account"}
BY_SETTINGS = {
	OLD_STRIPE: "stripe",
	"PayPal Settings": "paypal",
	OLD_WALLEE: "wallee",
	"Twint Bridge Settings": "twint",
	"Twint Settings": "twint",
	OLD_INVOICE: "on_account",
}
BY_WORD = {"stripe": "stripe", "paypal": "paypal", "payrexx": "payrexx", "wallee": "wallee", "twint": "twint"}
ROW_FIELDS = (
	"settlement",
	"only_customer_group",
	"payment_terms_template",
	"mode_of_payment",
	"restrict_payment_methods",
)
# A key says its mode in its first letters: a public key and a secret key must say the same one.
PUBLIC_KEY_MODES = {"pk_live_": "Live", "pk_test_": "Test"}
SECRET_KEY_MODES = {"sk_live_": "Live", "rk_live_": "Live", "sk_test_": "Test", "rk_test_": "Test"}
# Each rule of a method, as it reads once taken away again.
NO_RULE = {
	"name": "",
	"position": 0,
	"customer_groups": [],
	"terms": "",
	"minimum_age": 0,
	"allowed_countries": [],
	"installment_plans": [],
}
PLAN_COLUMNS = ("title", "payment_terms_template", "minimum_amount", "maximum_amount", "description")
# The name the old checkout gave a way to pay, and what else it said of it, which Commera words itself.
TITLE_FIELD = "checkout_title"
DISPLAY_FIELDS = ("checkout_description", "logo")
# What an old row can set on a method that has the field.
FIELD_ROWS = ("payment_terms_template", "mode_of_payment")


def get_old_rows() -> list[dict]:
	"""The old shop's ways to pay in its order, each with the gateway behind it: names and flags, never a key."""
	if not frappe.db.exists("DocType", OLD_ROWS):
		return []
	meta = frappe.get_meta(OLD_ROWS)
	fields = ["payment_gateway_account", *(name for name in ROW_FIELDS if meta.has_field(name))]
	rows = frappe.get_all(
		OLD_ROWS,
		filters={"parenttype": "Webshop Settings"},
		fields=fields,
		order_by="idx",
		limit_page_length=0,
	)
	# A transfer or an invoice moves the money without a gateway: its row may name no account.
	return [
		{**row, **get_gateway(row.payment_gateway_account), "place": place}
		for place, row in enumerate(rows, 1)
		if row.payment_gateway_account or row.get("settlement") in SETTLEMENTS
	]


def get_gateway(account: str | None) -> dict:
	name = account and frappe.db.get_value("Payment Gateway Account", account, "payment_gateway")
	gateway = {
		"gateway": name or account or "",
		"account": account or "",
		"settings": None,
		"controller": None,
	}
	if not (name and frappe.db.exists("DocType", "Payment Gateway")):
		return gateway
	meta = frappe.get_meta("Payment Gateway")
	if fields := [field for field in ("gateway_settings", "gateway_controller") if meta.has_field(field)]:
		found = frappe.db.get_value("Payment Gateway", gateway["gateway"], fields, as_dict=True) or {}
		gateway["settings"], gateway["controller"] = (
			found.get("gateway_settings"),
			found.get("gateway_controller"),
		)
	return gateway


def get_method(row: dict) -> str | None:
	"""The Commera method (its slug) the row becomes, or None where Commera has no such way to pay."""
	if method := SETTLEMENTS.get(row.get("settlement")):
		return method
	if method := BY_SETTINGS.get(row["settings"]):
		return method
	if row["settings"] == PROVIDER_CHANNELS and row["controller"]:
		if method := BY_WORD.get(cstr(row["controller"]).split("-")[0].lower()):
			return method
	return BY_WORD.get(cstr(row["gateway"]).replace("-", " ").split(" ")[0].lower())


def name_of(row: dict) -> str:
	return row["gateway"] or row["account"] or cstr(row.get("settlement"))


def get_unmatched() -> list[str]:
	"""The old gateways Commera has no equivalent of."""
	return sorted({name_of(row) for row in get_old_rows() if get_method(row) is None})


def is_whole(key: str) -> bool:
	"""A key left at its first letters ("sk_live_") was never typed."""
	return len(key.split("_", 2)[-1]) >= SHORTEST_KEY


def is_bare(key: str) -> bool:
	"""Blank, or nothing after the first letters every key has."""
	return key in ("", *PUBLIC_KEY_MODES, *SECRET_KEY_MODES)


def get_key_mode(public: str, secret: str) -> str | None:
	"""Live or Test, when both keys say the same; None for keys of two modes or of no known kind."""
	public_mode = next((mode for start, mode in PUBLIC_KEY_MODES.items() if public.startswith(start)), None)
	secret_mode = next((mode for start, mode in SECRET_KEY_MODES.items() if secret.startswith(start)), None)
	return public_mode if public_mode and public_mode == secret_mode else None


def read_old_stripe(rows: list[dict]) -> tuple[tuple[str, str] | None, str | None]:
	"""The old shop's public and secret keys, or why they cannot be taken: the account is not the one named."""
	if not frappe.db.exists("DocType", OLD_STRIPE):
		return None, None
	named = list(
		dict.fromkeys(
			row["controller"] for row in rows if row["settings"] == OLD_STRIPE and row["controller"]
		)
	)
	if named:
		found = [name for name in named if frappe.db.exists(OLD_STRIPE, name)]
		if len(found) < len(named):
			return None, "controller_missing"
		if len(found) > 1:
			return None, "several_accounts"
		name = found[0]
	elif len(only := frappe.get_all(OLD_STRIPE, pluck="name")) == 1:
		name = only[0]
	else:
		return None, None
	public, secret = read_stripe_account(name)
	if not (is_whole(public) and is_whole(secret)):
		return None, None
	return ((public, secret), None) if get_key_mode(public, secret) else (None, "keys_mismatch")


def read_stripe_account(name: str) -> tuple[str, str]:
	public = cstr(frappe.db.get_value(OLD_STRIPE, name, "publishable_key")).strip()
	return public, cstr(get_decrypted_password(OLD_STRIPE, name, "secret_key", raise_exception=False)).strip()


def read_pair(name: str) -> tuple[str, str] | None:
	"""The keys of a Stripe account of the ERP; None when one is missing, or they do not go together."""
	keys = read_stripe_account(name)
	return keys if all(map(is_whole, keys)) and get_key_mode(*keys) else None


def get_old_stripe_keys(rows: list[dict]) -> tuple[str, str] | None:
	return read_old_stripe(rows)[0]


def get_keys_to_enter() -> list[str]:
	"""The ways to pay that come over switched off: the merchant completes them in Commera."""
	grouped = group_by_method(get_old_rows())
	names = ["paypal"] if "paypal" in grouped else []
	if "stripe" in grouped and not get_old_stripe_keys(grouped["stripe"]):
		names.append("stripe")
	return names + [method for method, rows in grouped.items() if find_missing(method, rows)]


def find_missing(method: str, rows: list[dict]) -> str | None:
	"""What only the merchant can choose before the method goes on: the bank account of the transfer, or the provider's own."""
	if method not in (TRANSFER, *CHANNELS):
		return None
	settings = read_method(method)
	if not settings:
		return None
	if method in CHANNELS:
		return None if has_payments() and settings.has_account() else "provider_account"
	modes = get_company_qr_modes()
	chosen = (settings.get("mode_of_payment"), get_row_rules(rows)[1].get("mode_of_payment"))
	return "mode_of_payment" if len(modes) > 1 and not set(chosen) & set(modes) else None


def read_method(method: str):
	"""The settings of a method Commera offers here, else None."""
	from commera.api.admin.payments import get_payment_integration

	try:
		return frappe.get_doc(get_payment_integration(method)["settings_doctype"])
	except frappe.ValidationError:
		frappe.clear_last_message()
		return None


def get_company_qr_modes() -> list[str]:
	from commera.commera_b2b import offline
	from commera.setup.onboarding import get_default_company

	return offline.get_qr_modes(get_default_company())


def group_by_method(rows: list[dict]) -> dict[str, list[dict]]:
	"""The rows of each method, those that say how the money moves first."""
	grouped: dict[str, list[dict]] = {}
	for row in sorted(rows, key=lambda row: row.get("settlement") not in SETTLEMENTS):
		if method := get_method(row):
			grouped.setdefault(method, []).append(row)
	return grouped


def get_invoice_rules() -> tuple[dict, list[str]]:
	"""What the old pay-on-invoice settings ask (terms, age, countries, plans), and what has no place in Commera."""
	if not frappe.db.exists("DocType", OLD_INVOICE):
		return {}, []
	values, rules, unmatched = frappe.db.get_singles_dict(OLD_INVOICE), {}, []
	if cint(values.get("display_specific_conditions")) and values.get("terms_and_conditions"):
		rules["terms"] = values["terms_and_conditions"]
	if cint(values.get("age_control")) and cint(values.get("min_age")):
		rules["minimum_age"] = cint(values["min_age"])
	meta = frappe.get_meta(OLD_INVOICE)
	for key, fieldname, columns in (
		("allowed_countries", "restricted_countries", ("country",)),
		("installment_plans", "installment_plans", (*PLAN_COLUMNS, "fee_percentage")),
	):
		filters = {"parent": OLD_INVOICE, "parenttype": OLD_INVOICE}
		rows = frappe.get_all(
			meta.get_field(fieldname).options, filters=filters, fields=list(columns), order_by="idx"
		)
		if key == "allowed_countries" and rows:
			rules[key] = [row.country for row in rows]
		elif rows:
			rules[key] = [{**row, "fee_percent": row.get("fee_percentage")} for row in rows]
	if cstr(values.get("introduction_text")).strip():
		unmatched.append("invoice_introduction_text")
	return rules, unmatched


def get_row_rules(rows: list[dict]) -> tuple[dict, dict]:
	"""The rules and the plain fields the old rows of a method give."""
	groups = [row.get("only_customer_group") for row in rows]
	# A row for everybody opens the method to everybody, whatever the other rows say.
	rules = {"customer_groups": list(dict.fromkeys(groups))} if groups and all(groups) else {}
	# The buyers find the ways to pay under the names and in the order they know.
	rules["position"] = min(row["place"] for row in rows)
	if name := next(filter(None, map(get_title, rows)), None):
		rules["name"] = name
	fields = {}
	for fieldname in FIELD_ROWS:
		if value := next((row[fieldname] for row in rows if row.get(fieldname)), None):
			fields[fieldname] = value
	return rules, fields


def get_title(row: dict) -> str | None:
	if not (row["account"] and frappe.get_meta("Payment Gateway Account").has_field(TITLE_FIELD)):
		return None
	return cstr(frappe.db.get_value("Payment Gateway Account", row["account"], TITLE_FIELD)).strip() or None


def name_it(report: dict, key: str, name: str, code: str):
	report[key].setdefault(name, [])
	if code not in report[key][name]:
		report[key][name].append(code)


def get_display_fields() -> list[str]:
	meta = frappe.get_meta("Payment Gateway Account")
	return [fieldname for fieldname in DISPLAY_FIELDS if meta.has_field(fieldname)]


def add_outcome(report: dict, method: str, outcome: dict):
	for key, value in outcome.items():
		if key in ("carried", "to_enter"):
			report[key][method] = value
		elif key == "kept":
			report["kept"].append(method)
		else:
			name_it(report, "not_carried", f"{method}:{key}", value)


def start_report(rows: list[dict]) -> dict:
	"""What is said of each old row, whatever becomes of its method."""
	report, display = {"carried": {}, "kept": [], "to_enter": {}, "not_carried": {}}, get_display_fields()
	for row in rows:
		if not get_method(row):
			name_it(report, "not_carried", name_of(row), "no_equivalent")
		if cstr(row.get("restrict_payment_methods")).strip():
			name_it(report, "not_carried", row["account"] or name_of(row), "tile_restriction")
		if row["account"] and any(
			frappe.db.get_value("Payment Gateway Account", row["account"], field) for field in display
		):
			name_it(report, "not_carried", row["account"], "checkout_display")
	return report


def foresee_payments() -> dict:
	"""The report of a first run, read only. A rule Commera refuses is not in it: that is known once it is written."""
	rows = get_old_rows()
	report = start_report(rows)
	for method, method_rows in group_by_method(rows).items():
		add_outcome(report, method, foresee(method, method_rows))
	return report


def foresee(method: str, rows: list[dict]) -> dict:
	from commera.api.admin.integrations import is_profile_enabled
	from commera.api.admin.payments import get_payment_integration

	try:
		integration = get_payment_integration(method)
	except frappe.ValidationError:
		frappe.clear_last_message()
		return {"not_offered": "no_equivalent"}
	if is_profile_enabled(integration):
		return {"kept": True}
	return decide(method, rows, frappe.get_doc(integration["settings_doctype"]))[-1]


def run_payments(journal: dict) -> dict:
	"""Turn on each way to pay the old shop offered and carry what it set; name what cannot come over."""
	state = journal.setdefault(STEP, {})
	carried, kept = state.setdefault("carried", {}), state.setdefault("kept", [])
	rows = get_old_rows()
	report = start_report(rows)
	for method, method_rows in group_by_method(rows).items():
		if method in kept:
			report["kept"].append(method)
		elif method in carried:
			# Done by an earlier run: what it said of the method is said again, the method is not touched.
			add_outcome(report, method, carried[method].get("named", {}))
		else:
			outcome = carry(method, method_rows, carried)
			if outcome.get("kept"):
				kept.append(method)
			add_outcome(report, method, outcome)
	state["named"] = {key: report[key] for key in ("to_enter", "not_carried")}
	return report


def get_undo_profile(undo: dict) -> dict:
	return {
		"profile_doctype": PROFILE_DOCTYPE,
		"label": undo["label"],
		"profile_settings_fieldname": "gateway_settings",
		"settings_doctype": undo["doctype"],
	}


def carry(method: str, rows: list[dict], carried: dict) -> dict:
	"""One method: its keys, plain fields and rules, then its switch. A failure leaves the method as it was."""
	from commera.api.admin.payments import get_payment_integration
	from commera.commera_payment_gateways.connectors import clear_available_payment_modes

	try:
		integration = get_payment_integration(method)
	except frappe.ValidationError:
		return {"not_offered": "no_equivalent"}
	doctype, label = integration["settings_doctype"], integration["label"]
	if cint(frappe.db.get_value(PROFILE_DOCTYPE, label, "enabled")):
		return {"kept": True}
	frappe.db.savepoint(f"payments_{method}")
	try:
		undo = {
			"doctype": doctype,
			"label": label,
			"on": False,
			"fields": {},
			"written": {},
			"rules": [],
			"rule_values": {},
			"named": {},
		}
		named, on = carry_settings(method, rows, doctype, undo)
		undo["on"] = on
		if on:
			turn_on(integration)
		undo["named"] = named
		carried[method] = undo
		return {**named, "carried": {"on": on, "rules": undo["rules"]}}
	except Exception as error:
		frappe.db.rollback(save_point=f"payments_{method}")
		frappe.clear_document_cache(doctype, doctype)
		clear_available_payment_modes()
		return {"failed": describe_error(method, error)}


def describe_error(method: str, error: Exception) -> str:
	"""Why a method failed. Stripe's is never more than the kind of error: a key could be in its words."""
	if method == "stripe":
		return type(error).__name__
	return f"{type(error).__name__}: {cstr(error)[:160]}"


def decide_keys(method: str, rows: list[dict], settings) -> tuple[bool, dict]:
	"""Whether the method goes on, and what is said of its keys.

	Stripe goes on only when the account of the former shop is the one connected in Neoffice, whose keys are read at each
	payment (neoffice_stripe.py): none is copied, and the shop never changes account without a word.
	"""
	if method != "stripe":
		return method != "paypal", {}
	from commera.commera_payment_gateways.neoffice_stripe import find_connected_keys

	keys, problem = read_old_stripe(rows)
	if problem:
		return False, {"old_keys": problem}
	if not keys:
		return False, ({"old_keys": "commera_keys_unchecked"} if have_keys(settings) else {})
	connected_keys = find_connected_keys()
	if connected_keys != keys:
		return False, ({"old_keys": "several_accounts"} if connected_keys else {})
	return True, {}


def decide(method: str, rows: list[dict], settings) -> tuple[dict, dict, bool, dict]:
	"""What the rows ask of the method, read only: its rules, its fields, whether it goes on, and what is said of it."""
	rules, fields = get_row_rules(rows)
	named = {}
	if method == "on_account":
		if any(row["settings"] == OLD_INVOICE for row in rows):
			invoice_rules, unmatched = get_invoice_rules()
			rules.update(invoice_rules)
			named.update({name: "no_equivalent" for name in unmatched})
		if not rules.get("customer_groups"):
			named["audience"] = "resellers_only"
	if method == TRANSFER:
		fields = keep_qr_mode(fields, named)
	for fieldname in [name for name in fields if not settings.meta.has_field(name)]:
		named[fieldname] = "no_equivalent"
		fields.pop(fieldname)
	on, key_words = decide_keys(method, rows, settings)
	named.update(key_words)
	missing = find_missing(method, rows)
	on = on and not missing
	if missing:
		named["to_enter"] = [missing]
	elif method == "paypal" or (not on and not have_keys(settings)):
		named["to_enter"] = ["api_keys"]
	elif on and method == "stripe" and not hears_of_payments(settings):
		named["to_enter"] = ["webhook_secret"]
	return rules, fields, on, named


def carry_settings(method: str, rows: list[dict], doctype: str, undo: dict) -> tuple[dict, bool]:
	"""Write what the rows say on the method's settings, where those are still empty; say whether it can go on."""
	settings = frappe.get_doc(doctype)
	settings.flags.ignore_permissions = True
	rules, fields, on, named = decide(method, rows, settings)
	settings.flags.ignore_mandatory = not on
	old_mode = settings.get("mode_of_payment")
	for fieldname, value in fields.items():
		if not settings.get(fieldname):
			undo["fields"][fieldname] = settings.get(fieldname)
			undo["written"][fieldname] = value
			settings.set(fieldname, value)
	if on and settings.meta.has_field("enabled"):
		settings.set("enabled", 1)
	if undo["fields"] or on:
		settings.save()
		# The transfer picks its only mode of payment itself when saved: that choice is undone too.
		new_mode = settings.get("mode_of_payment")
		if new_mode != old_mode and "mode_of_payment" not in undo["fields"]:
			undo["fields"]["mode_of_payment"], undo["written"]["mode_of_payment"] = old_mode, new_mode
	frappe.clear_document_cache(doctype, doctype)
	named.update(write_rules(doctype, rules, undo))
	return named, on


def draw_wallee_in_the_page(journal: dict):
	"""When this shop opens, and not before: the former one reads the same account, and draws the first of its methods alone.
	The card is typed on the checkout, as Stripe's is, unless somebody had chosen the lightbox."""
	from commera.commera_payment_gateways.neoffice_stripe import is_profile_on

	if not is_profile_on("Wallee") or not has_payments():
		return
	provider = frappe.get_doc("Wallee Gateway Settings").find_provider()
	if frappe.db.get_value(OLD_WALLEE, provider, "payment_mode") == "Redirect":
		frappe.db.set_value(OLD_WALLEE, provider, "payment_mode", "iFrame")
		journal[DRAWN_IN_THE_PAGE] = provider


def send_to_wallees_page(journal: dict):
	"""When the former shop sells again, as it did; not where somebody chose otherwise since."""
	provider = journal.pop(DRAWN_IN_THE_PAGE, None)
	if provider and frappe.db.get_value(OLD_WALLEE, provider, "payment_mode") == "iFrame":
		frappe.db.set_value(OLD_WALLEE, provider, "payment_mode", "Redirect")


def hears_of_payments(settings) -> bool:
	"""Stripe tells the shop of each payment: by the account connected in Neoffice, or at an address of the shop's own."""
	from commera.commera_payment_gateways.neoffice_stripe import find_account

	return bool(settings.get("webhook_secret") or (find_account() or {}).get("tells"))


def have_keys(settings) -> bool:
	"""The merchant has already typed both keys of the method in Commera."""
	own_keys = (settings.get("public_key"), settings.get_password("private_key", raise_exception=False))
	return not any(is_bare(cstr(key).strip()) for key in own_keys)


def keep_qr_mode(fields: dict, named: dict) -> dict:
	"""The transfer draws its QR bill with a mode of payment that has an IBAN and an account of the company."""
	mode = fields.get("mode_of_payment")
	if mode and mode not in get_company_qr_modes():
		named["mode_of_payment"] = "not_a_qr_mode"
		return {key: value for key, value in fields.items() if key != "mode_of_payment"}
	return fields


def write_rules(doctype: str, rules: dict, undo: dict) -> dict:
	"""Each rule on its own, only where the method has none: a rule Commera refuses does not stop the others."""
	from commera.commera_b2b.method_rules import read_method_rules, write_method_rules

	current, named = read_method_rules(doctype), {}
	for key, value in rules.items():
		if not value or current.get(key):
			continue
		frappe.db.savepoint("payments_rule")
		try:
			write_method_rules(doctype, {key: value})
			undo["rules"].append(key)
		except frappe.ValidationError as error:
			frappe.db.rollback(save_point="payments_rule")
			named[key] = f"refused: {cstr(error)[:160]}"
	frappe.clear_document_cache(doctype, doctype)
	# What was written, as it reads: a rule the merchant changed since is not taken away again.
	written = read_method_rules(doctype)
	undo["rule_values"] = {key: written.get(key) for key in undo["rules"]}
	return named


def turn_on(integration: dict):
	"""What the dashboard does when a method is switched on, minus the call to the provider that tries the keys."""
	from commera.api.admin.integrations import save_profile

	save_profile(integration, 1)
	if on_enable := integration.get("on_enable"):
		on_enable(integration)


def undo_payments(journal: dict) -> dict:
	"""Put every carried method back as it was: its switch, its keys, its fields and its rules.

	What the merchant changed since is left as it is: a method he switched on, a rule or a field he rewrote."""
	from commera.api.admin.integrations import save_profile
	from commera.commera_b2b.method_rules import read_method_rules, write_method_rules

	undone = []
	for method, undo in reversed(list(journal.get(STEP, {}).get("carried", {}).items())):
		doctype = undo["doctype"]
		if not undo.get("on", True) and cint(frappe.db.get_value(PROFILE_DOCTYPE, undo["label"], "enabled")):
			# Completed and turned on by the merchant: without the rules it came with, it would open to everyone.
			continue
		if undo.get("on", True):
			save_profile(get_undo_profile(undo), 0)
		now = read_method_rules(doctype)
		for key in undo["rules"]:
			if key in undo.get("rule_values", {}) and now.get(key) != undo["rule_values"][key]:
				continue
			write_method_rules(doctype, {key: NO_RULE[key]})
		for fieldname, old in undo["fields"].items():
			written = undo.get("written", {})
			if fieldname in written and frappe.db.get_single_value(doctype, fieldname) != written[fieldname]:
				continue
			frappe.db.set_single_value(doctype, fieldname, old)
		frappe.clear_document_cache(doctype, doctype)
		undone.append(method)
	return {"undone": undone}
