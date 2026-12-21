# //// Neoffice — added file (no upstream equivalent). What a payment method is offered to, costs and asks.
"""Each connector's settings carry its rules (note 116 § 2.3):

- the shops (the theme's Website Profile) and the customer groups it is offered to; nothing ticked means every one,
  except paying on an invoice, which is never public: then approved resellers only;
- a surcharge in percent of the total, worked out by the theme (neoffice_theme.payment_fee) on the cart, the order
  and the invoice, its VAT by the rates of the sale (LTVA art. 24);
- terms of its own, accepted before paying, and a minimum age.
"""

import frappe
from frappe import _
from frappe.utils.data import cint, flt, getdate

from commera import shop
from commera.cart_charges import get_charge_amount, reindex_taxes
from commera.commera_b2b.offline import ACCOUNT, get_method_settings
from commera.commera_payment_gateways.connectors import (
	PROFILE_DOCTYPE,
	get_available_payment_modes,
)
from commera.core import system_user_session

SHOPS_FIELD = "neo_shops"
GROUPS_FIELD = "neo_customer_groups"
FEE_FIELD = "neo_fee_percent"
TERMS_FIELD = "neo_terms"
MIN_AGE_FIELD = "neo_minimum_age"
FIRST_ORDER_FIELD = "neo_on_account_after_first_payment"
BIRTHDAY_FIELD = "birthday"
# The theme leaves a document without its payment fee when this is off.
THEME_FEE_FIELD = "apply_payment_fee"


def is_offered(quotation, method: str) -> bool:
	"""Whether the method's rules let this cart see it."""
	settings = get_method_settings(method)
	if not settings:
		return True
	shops = [row.website_profile for row in settings.get(SHOPS_FIELD) or []]
	if shops and get_shop(quotation) not in shops:
		return False
	if is_under_age(quotation, settings):
		return False
	groups = get_method_groups(settings)
	# A guest's cart names whoever typed that e-mail: it never proves the customer or their group.
	is_guest_cart = bool(quotation.get("custom_guest_cart_key"))
	if method == ACCOUNT:
		return not is_guest_cart and may_pay_on_account(quotation, groups)
	if not groups:
		return True
	return not is_guest_cart and bool(get_customer_lineage(quotation) & set(groups))


def get_shop(quotation) -> str | None:
	"""The Website Profile the cart was made on, else the one serving the request, else the default one."""
	current = getattr(frappe.local, "website_profile", None)
	return quotation.get(shop.STAMP_FIELD) or current or shop.get_default_name() or None


def get_method_groups(settings) -> list[str]:
	if rows := settings.get(GROUPS_FIELD):
		return [row.customer_group for row in rows]
	# The one group of the offline and gateway settings, until their screen offers several.
	group = settings.get("only_customer_group") or settings.get("custom_only_customer_group")
	return [group] if group else []


def get_customer(quotation) -> str | None:
	return quotation.get("party_name") if quotation.get("quotation_to") == "Customer" else None


def get_customer_lineage(quotation) -> set[str]:
	"""The buyer's customer group and every group above it."""
	customer = get_customer(quotation)
	group = customer and frappe.db.get_value("Customer", customer, "customer_group")
	bounds = group and frappe.db.get_value("Customer Group", group, ["lft", "rgt"], as_dict=True)
	if not bounds:
		return set()
	return set(
		frappe.get_all(
			"Customer Group",
			filters={"lft": ("<=", bounds.lft), "rgt": (">=", bounds.rgt)},
			pluck="name",
		)
	)


def may_pay_on_account(quotation, groups: list[str]) -> bool:
	"""A reseller only: of a ticked group, or an approved one when none is ticked. A group whose first order is paid
	by transfer waits for one paid invoice of the customer, whatever else says yes."""
	customer = get_customer(quotation)
	if not customer:
		return False
	lineage = get_customer_lineage(quotation)
	if groups and not lineage & set(groups):
		return False
	if pays_first_order_by_transfer(lineage):
		return has_paid_invoice(customer, quotation.company)
	return bool(groups) or is_reseller(quotation)


def is_reseller(quotation) -> bool:
	"""An approved business account, or one not refused of a group the cart's shop for businesses admits."""
	customer = get_customer(quotation)
	if not customer:
		return False
	has_status = frappe.get_meta("Customer").has_field("commera_b2b_status")
	status = has_status and frappe.db.get_value("Customer", customer, "commera_b2b_status")
	if status in ("Approved", "Rejected"):
		return status == "Approved"
	groups = shop.get_reseller_groups(quotation.get(shop.STAMP_FIELD))
	return bool(groups and get_customer_lineage(quotation) & groups)


def pays_first_order_by_transfer(lineage: set[str]) -> bool:
	if not lineage or not frappe.get_meta("Customer Group").has_field(FIRST_ORDER_FIELD):
		return False
	return bool(frappe.db.exists("Customer Group", {"name": ("in", list(lineage)), FIRST_ORDER_FIELD: 1}))


def has_paid_invoice(customer: str, company: str) -> bool:
	return bool(
		frappe.db.exists(
			"Sales Invoice",
			{"customer": customer, "company": company, "docstatus": 1, "is_return": 0, "status": "Paid"},
		)
	)


# Age


def get_buyer_contact(quotation) -> str | None:
	# A guest's cart names whoever typed that e-mail: their stored birth date is neither read nor written.
	if quotation.get("custom_guest_cart_key"):
		return None
	if contact := quotation.get("contact_person"):
		return contact
	email = quotation.get("contact_email")
	return email and frappe.db.get_value("Contact Email", {"email_id": email}, "parent")


def get_buyer_age(quotation) -> int | None:
	contact = get_buyer_contact(quotation)
	if not contact or not frappe.get_meta("Contact").has_field(BIRTHDAY_FIELD):
		return None
	birthday = frappe.db.get_value("Contact", contact, BIRTHDAY_FIELD)
	return get_age(birthday) if birthday else None


def get_age(birthday) -> int:
	born, today = getdate(birthday), getdate()
	return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def is_company_buyer(quotation) -> bool:
	customer = get_customer(quotation)
	return bool(customer) and frappe.db.get_value("Customer", customer, "customer_type") == "Company"


def is_under_age(quotation, settings) -> bool:
	"""A company buyer has no age; an unknown age is asked at checkout (check_age)."""
	minimum = cint(settings.get(MIN_AGE_FIELD))
	if not minimum or is_company_buyer(quotation):
		return False
	age = get_buyer_age(quotation)
	return age is not None and age < minimum


def check_age(quotation, settings, birth_date: str | None):
	"""Before the order: a method with a minimum age takes a buyer whose age is known and enough."""
	minimum = cint(settings.get(MIN_AGE_FIELD))
	if not minimum or is_company_buyer(quotation):
		return
	age = get_buyer_age(quotation)
	if age is None and birth_date:
		age = get_age(birth_date)
		if contact := get_buyer_contact(quotation):
			frappe.db.set_value(
				"Contact", contact, BIRTHDAY_FIELD, getdate(birth_date), update_modified=False
			)
	if age is None or age < minimum:
		refuse(_("This payment method needs you to be at least {0} years old.").format(minimum), quotation)


# Terms


def check_method_terms(quotation, settings, accepted: bool):
	if settings.get(TERMS_FIELD) and not accepted:
		refuse(
			_("Please accept the terms of this payment method: {0}.").format(_(settings.get(TERMS_FIELD))),
			quotation,
		)


def check_method_conditions(
	quotation, method: str, birth_date: str | None = None, accepted_method_terms: bool = False
):
	if settings := get_method_settings(method):
		check_age(quotation, settings, birth_date)
		check_method_terms(quotation, settings, accepted_method_terms)


def refuse(message: str, quotation):
	from commera.checkout_state import refuse_payment

	refuse_payment(message, quotation.name)


# Surcharge


def fee_engine():
	"""The theme's fee calculation (neoffice_theme.payment_fee), or None: without it a shop offers no surcharge."""
	try:
		from neoffice_theme import payment_fee
	except ImportError:
		return None
	installed = "neoffice_theme" in frappe.get_installed_apps()
	return payment_fee if installed and hasattr(payment_fee, "DOCUMENT_PERCENT_FIELD") else None


def get_fee_percent(method: str | None) -> float:
	settings = method and frappe.db.exists(PROFILE_DOCTYPE, method) and get_method_settings(method)
	return flt(settings.get(FEE_FIELD)) if settings else 0.0


def remove_method_fee(quotation) -> bool:
	"""The surcharge of an earlier choice goes: the cart's percentage and the rows added for it."""
	engine = fee_engine()
	if not engine or not flt(quotation.get(engine.DOCUMENT_PERCENT_FIELD)):
		return False
	quotation.set(engine.DOCUMENT_PERCENT_FIELD, 0)
	quotation.taxes = [row for row in quotation.taxes if not row.get("is_payment_fee")]
	reindex_taxes(quotation)
	quotation.calculate_taxes_and_totals()
	return True


def apply_method_fee(quotation, method: str | None) -> bool:
	"""Replace the cart's surcharge by the one of the chosen method. Whether the cart changed.

	The percentage travels on the document (quote, order, invoice) and the theme works the rows out, VAT by rate."""
	changed = remove_method_fee(quotation)
	percent = get_fee_percent(method)
	if percent <= 0:
		return changed
	engine = fee_engine()
	if not engine or not engine.fee_account(quotation.company):
		frappe.log_error(
			"Payment surcharge not charged",
			f"{method} has a surcharge of {percent}% that company {quotation.company} cannot book.",
		)
		return changed
	quotation.set(engine.DOCUMENT_PERCENT_FIELD, percent)
	if quotation.meta.has_field(THEME_FEE_FIELD):
		quotation.set(THEME_FEE_FIELD, 1)  # The buyer saw it: the order and its invoice carry it.
	# The buyer's own cart, elevated as save_cart_quotation does: a cart without VAT rows gets them from its
	# items, and a buyer may not read an Item.
	with system_user_session():
		engine.apply_payment_fee(quotation, force=True)
	return True


def price_with_method(quotation, method: str | None):
	"""A copy of a document that is not re-priced itself (a sent quote), with the surcharge of `method`."""
	priced = frappe.get_doc(quotation.as_dict())
	apply_method_fee(priced, method)
	return priced


def carry_method_fee(quotation, priced):
	"""A sent quote keeps its lines and totals: it carries the percentage, and its order gets the rows."""
	engine = fee_engine()
	if not engine or not quotation.meta.has_field(engine.DOCUMENT_PERCENT_FIELD):
		return
	percent = flt(priced.get(engine.DOCUMENT_PERCENT_FIELD))
	if not percent and not flt(quotation.get(engine.DOCUMENT_PERCENT_FIELD)):
		return
	values = {engine.DOCUMENT_PERCENT_FIELD: percent}
	if quotation.meta.has_field(THEME_FEE_FIELD):
		values[THEME_FEE_FIELD] = cint(bool(percent))
	quotation.db_set(values, update_modified=False)


def get_quote_total_with_fee(quotation) -> float:
	"""What a gateway must have charged for a sent quote: its total, plus the surcharge it carries."""
	engine = fee_engine()
	if not engine or not flt(quotation.get(engine.DOCUMENT_PERCENT_FIELD)):
		return get_charge_amount(quotation)
	priced = frappe.get_doc(quotation.as_dict())
	with system_user_session():
		engine.apply_payment_fee(priced, force=True)
	return get_charge_amount(priced)


def get_method_fee_summaries(quotation, total: float) -> dict[str, dict]:
	"""For the checkout page: what each method with a surcharge adds to `total`, priced on an unsaved copy."""
	summaries = {}
	for method in get_available_payment_modes():
		if get_fee_percent(method) <= 0:
			continue
		priced = frappe.get_doc(quotation.as_dict())
		if apply_method_fee(priced, method):
			amount = get_charge_amount(priced)
			summaries[method] = {
				"amount": flt(amount - total, quotation.precision("grand_total")),
				"total": amount,
			}
	return summaries


# The merchant's screen: the rules alone, never a setting of the gateway.

# The rules a merchant may set, and the old single-group fields that a saved list replaces.
RULE_KEYS = ("shops", "customer_groups", "fee_percent", "terms", "minimum_age")
SINGLE_GROUP_FIELDS = ("only_customer_group", "custom_only_customer_group")


def read_method_rules(settings_doctype: str) -> dict:
	"""What a method is offered to, costs and asks, and what there is to choose from. Names only."""
	settings = frappe.get_cached_doc(settings_doctype)
	return {
		"shops": [row.website_profile for row in settings.get(SHOPS_FIELD) or []],
		"customer_groups": get_method_groups(settings),
		"fee_percent": flt(settings.get(FEE_FIELD)),
		"terms": settings.get(TERMS_FIELD) or "",
		"minimum_age": cint(settings.get(MIN_AGE_FIELD)),
		"surcharge_available": bool(fee_engine()),
		"options": {
			"shops": get_names("Website Profile") if frappe.db.exists("DocType", "Website Profile") else [],
			"customer_groups": get_names("Customer Group", {"parent_customer_group": ("!=", "")}),
			"terms": get_names("Terms and Conditions", {"selling": 1, "disabled": 0}),
		},
	}


def get_names(doctype: str, filters: dict | None = None) -> list[str]:
	return frappe.get_all(doctype, filters=filters, pluck="name", order_by="name")


def write_method_rules(settings_doctype: str, rules: dict):
	"""Write the rules given and only those. The settings are not saved as a document: no key of the gateway is
	read or written, and its controller does not run."""
	if unknown := set(rules) - set(RULE_KEYS):
		frappe.throw(_("{0} has no field {1}").format(settings_doctype, ", ".join(sorted(unknown))))
	values = {}
	if "fee_percent" in rules:
		values[FEE_FIELD] = flt(rules["fee_percent"])
		validate_method_rules(frappe._dict(values))
	if "terms" in rules:
		check_exist("Terms and Conditions", [rules["terms"]] if rules["terms"] else [])
		values[TERMS_FIELD] = rules["terms"] or None
	if "minimum_age" in rules:
		values[MIN_AGE_FIELD] = max(cint(rules["minimum_age"]), 0)
	if "shops" in rules:
		check_exist("Website Profile", rules["shops"] or [])
		replace_rows(settings_doctype, SHOPS_FIELD, "Commera Shop Link", "website_profile", rules["shops"])
	if "customer_groups" in rules:
		groups = rules["customer_groups"]
		check_exist("Customer Group", groups or [])
		replace_rows(settings_doctype, GROUPS_FIELD, "Commera Customer Group Link", "customer_group", groups)
		meta = frappe.get_meta(settings_doctype)
		values.update({field: None for field in SINGLE_GROUP_FIELDS if meta.has_field(field)})
	for fieldname, value in values.items():
		frappe.db.set_single_value(settings_doctype, fieldname, value)
	frappe.clear_document_cache(settings_doctype, settings_doctype)


def check_exist(doctype: str, names: list):
	for name in names:
		if not frappe.db.exists(doctype, name):
			raise frappe.DoesNotExistError(f"{doctype} {name}")


def replace_rows(settings_doctype: str, fieldname: str, child_doctype: str, key: str, values: list | None):
	parent = {"parent": settings_doctype, "parenttype": settings_doctype, "parentfield": fieldname}
	frappe.db.delete(child_doctype, parent)
	for idx, value in enumerate(dict.fromkeys(values or []), 1):
		frappe.get_doc({"doctype": child_doctype, "idx": idx, key: value, **parent}).db_insert()


# Settings


def validate_method_rules(doc, method=None):
	"""validate of every connector settings (hooks.py): a surcharge needs a sensible percentage and an account."""
	percent = flt(doc.get(FEE_FIELD))
	if not percent:
		return
	if percent < 0 or percent > 100:
		frappe.throw(_("A surcharge is a percentage between 0 and 100."))
	engine = fee_engine()
	if not engine:
		frappe.throw(_("Surcharges are not available on this site."))
	company = frappe.db.get_single_value("Commera Settings", "company") or frappe.defaults.get_global_default(
		"company"
	)
	if company and not engine.fee_account(company):
		frappe.throw(_("Set the account of payment surcharges first: Company, Default accounts."))
