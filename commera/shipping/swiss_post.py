# //// Neoffice — added file (no upstream equivalent)
"""Swiss Post, as the shop uses it: parcel labels, stamps, and what they cost.

The ERP's app `swisspost_barcode` talks to Swiss Post, and holds its accounts and its public prices. This module is the only
one of Commera that calls it (SwissPostApp), so a test plays a fake in its place: no label and no stamp is ever ordered by a
test. Who may act is checked by the callers; they run these calls as the system user, since a shop's admin holds no right on
the ERP's shipments and must never read the secret of an account.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt, get_datetime, now_datetime, time_diff_in_seconds

from commera.shipping.providers import PROFILE_DOCTYPE

APP = "swisspost_barcode"
CARRIER = "La Poste"
CURRENCY = "CHF"
HOME_COUNTRY = "Switzerland"

SETTINGS_DOCTYPE = "Swiss Post Shipping Settings"
PARCEL, STAMP = "parcel", "stamp"
ACCOUNT_DOCTYPES = {PARCEL: "SwissPost Barcode Settings", STAMP: "SwissPost Webstamp Settings"}
# What the shop calls the fields of an account, and the ERP's own names.
ACCOUNT_FIELDS = {
	PARCEL: {
		"licence": "frankinglicense",
		"client_identifier": "client_identifier",
		"client_secret": "client_secret",
		"interface": "api_interface",
	},
	STAMP: {
		"user": "userid",
		"password": "password",
		"company": "sender_company",
		"street": "sender_street",
		"zip": "sender_zip",
		"city": "sender_city",
	},
}
NEW_ACCOUNT = {PARCEL: {"name_swisspost": "La Poste"}, STAMP: {"config_name": "WebStamp"}}

ECONOMY, PRIORITY, MOON = "PostPac Economy", "PostPac Priority", "Swiss-Express Moon"
BULKY_ECONOMY, BULKY_PRIORITY = "Bulky goods Economy", "Bulky goods Priority"
# The first ones are shown first, the others on demand.
SERVICES = (ECONOMY, PRIORITY, BULKY_ECONOMY, BULKY_PRIORITY, MOON)
MAIN_SERVICES = (ECONOMY, PRIORITY)
# The big letters of the printed label.
MARKS = {ECONOMY: "ECO", PRIORITY: "PRI"}
# What a return label paid at the counter takes off the usual price.
COUNTER_DISCOUNT = "CHF 1.50"
LABEL_SIZES = ("A5", "A6", "A7")
DEFAULT_LABEL_SIZE = "A6"
STAMP_SERVICE = "WebStamp:"
# The stamps shown first: the cheapest of each kind of delivery that carries the weight.
SUGGESTED_TRACKED, SUGGESTED_UNTRACKED = 3, 2
TRACKING_PAGE = "https://www.post.ch/swisspost-tracking?formattedParcelCodes={0}"
IDENT_CODE = re.compile(r"(\d{2})(\d{2})(\d{6})(\d{8})")
# A request is stopped after two minutes at most: past this, none still waits for its stamp. The merchant reads the same
# two minutes: a longer wait here would refuse who waited what the message says.
LONGEST_ANSWER_SECONDS = 120


class LabelRefusedError(frappe.ValidationError):
	pass


class StampUncertainError(frappe.ValidationError):
	"""Swiss Post was asked for a stamp and never answered: it may be charged (keep_asked_stamp)."""


class SwissPostApp:
	"""The calls to the ERP's app. A fake with the same methods stands in for it in the tests (use_swiss_post)."""

	def get_accounts(self, kind: str) -> list[dict]:
		fields = {
			PARCEL: [
				"name",
				"frankinglicense as licence",
				"return_frankinglicense as return_licence",
				"client_identifier",
				"api_interface as interface",
			],
			STAMP: ["name", "userid as user", "environment"],
		}
		return frappe.get_all(ACCOUNT_DOCTYPES[kind], fields=fields[kind], order_by="creation asc")

	def save_account(self, kind: str, name: str | None, values: dict) -> str:
		doctype = ACCOUNT_DOCTYPES[kind]
		account = frappe.get_doc(doctype, name) if name else frappe.new_doc(doctype)
		if not name:
			account.update({"language": "fr", **NEW_ACCOUNT[kind]})
		account.update({ACCOUNT_FIELDS[kind][key]: value for key, value in values.items()})
		account.save(ignore_permissions=True)
		return account.name

	def check_account(self, kind: str, name: str) -> dict:
		if kind == PARCEL:
			from swisspost_barcode.swisspost_barcode.doctype.swisspost_barcode_settings import (
				swisspost_barcode_settings as parcels,
			)

			return parcels.test_connection({"name_swisspost": name})
		from swisspost_barcode.swisspost_barcode.doctype.swisspost_webstamp_settings import (
			swisspost_webstamp_settings as stamps,
		)

		return stamps.test_connection(name)

	def get_public_prices(self, service: str) -> list[tuple]:
		"""((heaviest parcel in kg, price), …), the lightest first."""
		from swisspost_barcode.swiss_post_prices import PARCELS

		return [(grams / 1000, price) for grams, price in PARCELS.get(service, ())]

	def get_supplements(self) -> dict[str, float]:
		from swisspost_barcode.swiss_post_prices import SUPPLEMENTS

		return SUPPLEMENTS

	def get_rules(self, service: str) -> dict:
		"""What a service takes: the sizes of its label, the options, and {code: what it asks of the postman}."""
		from swisspost_barcode.swisspost_barcode.doctype.swisspost_barcode_settings.swisspost_barcode_settings import (
			BARCODE_EXCLUSIONS,
			DELIVERY_METHODS,
			FORMAT_RESTRICTIONS,
			HANDLING_OPTIONS,
		)

		code = next((code for code, name in DELIVERY_METHODS.items() if name == service), None)
		# « Notify by telephone » is left out: the app sends no number with it.
		excluded = {"zaw3213", *BARCODE_EXCLUSIONS.get(code, ())}
		return {
			"sizes": [
				size
				for size in LABEL_SIZES
				if "ALL" in FORMAT_RESTRICTIONS[size] or service in FORMAT_RESTRICTIONS[size]
			],
			"options": [option for option in self.get_supplements() if option not in excluded],
			"instructions": {
				option: text for option, text in HANDLING_OPTIONS.items() if option not in excluded
			},
		}

	def make_parcel_label(self, account: str, shipment: str, details: dict, recipient: str) -> dict:
		from swisspost_barcode.swisspost_barcode.doctype.swisspost_barcode_settings.swisspost_barcode_settings import (
			generate_swisspost_barcode,
		)

		config = {
			"configuration": account,
			"delivery_methods": details["service"],
			"pdf_size": details["size"],
			"handling_options": details["instructions"],
			"recipient_name": recipient,
			**{option: 1 for option in details["options"]},
		}
		return generate_swisspost_barcode(config, shipment)

	def save_return_licence(self, account: str, licence: str) -> str:
		"""The licence of the labels the buyers pay at the counter, as it is typed; what Swiss Post never writes is refused."""
		from swisspost_barcode.return_label import save_return_licence

		return save_return_licence(account, licence)

	def make_return_label(
		self, account: str, reference: str, buyer: dict, store: dict, size: str, *, buyer_pays: bool = False
	) -> dict:
		"""{success, tracking_number, pdf, message, reason}: the parcel goes from the buyer to the store. Swiss Post invoices
		the store once it is posted, or the buyer pays at the counter. No Shipment is written: a return has none."""
		from swisspost_barcode.return_label import SENDER, SHOP, order_return_label

		paid_by = SENDER if buyer_pays else SHOP
		return order_return_label(account, reference, buyer, store, size=size, paid_by=paid_by)

	def get_stamps(self, account: str, *, fresh: bool = False) -> list[dict]:
		"""The catalogue, which the ERP's app keeps for an hour unless it is asked `fresh`."""
		from swisspost_barcode.swisspost_barcode.doctype.swisspost_webstamp_settings.swisspost_webstamp_settings import (
			get_webstamp_products,
		)
		from swisspost_barcode.swisspost_barcode.webstamp.client import WebstampError

		try:
			return get_webstamp_products(account, force_refresh=cint(fresh))
		except WebstampError as error:
			frappe.throw(
				_("Swiss Post's catalogue of stamps cannot be read: {0}").format(cstr(error.message))
			)

	def preview_stamp(self, account: str, stamp: dict, recipient: dict) -> dict:
		from swisspost_barcode.swisspost_barcode.doctype.swisspost_webstamp_order.swisspost_webstamp_order import (
			preview_stamp,
		)

		return preview_stamp(account, stamp["number"], product_name=stamp["name"], **recipient)

	def get_label_format(self) -> str | None:
		return get_roomiest_label_format()

	def order_stamp(
		self,
		account: str,
		stamp: dict,
		recipient: dict,
		reference: str,
		shipment: str,
		label_format: str | None,
	) -> dict:
		from swisspost_barcode.swisspost_barcode.doctype.swisspost_webstamp_order.swisspost_webstamp_order import (
			order_stamp,
		)

		return order_stamp(
			account,
			stamp["number"],
			product_name=stamp["name"],
			product_price=stamp["price"],
			reference=reference,
			document_type="Shipment",
			document_name=shipment,
			print_target="Label" if label_format else "Document",
			label_format=label_format,
			**recipient,
		)


def get_roomiest_label_format() -> str | None:
	"""The site's label a stamp keeps its size on, the default one when several do. None without a label printer: the stamp
	is then printed as Swiss Post draws it."""
	from swisspost_barcode.swisspost_barcode.webstamp.label import DEFAULT_STAMP_MM, fit_stamp, label_formats

	formats = label_formats()
	if not formats:
		return None
	return max(formats, key=lambda row: fit_stamp(*DEFAULT_STAMP_MM, row["width"], row["height"])["scale"])[
		"name"
	]


def get_swiss_post():
	return frappe.flags.commera_swiss_post or SwissPostApp()


@contextmanager
def use_swiss_post(stand_in) -> Iterator[None]:
	previous = frappe.flags.commera_swiss_post
	frappe.flags.commera_swiss_post = stand_in
	try:
		yield
	finally:
		frappe.flags.commera_swiss_post = previous


def is_installed() -> bool:
	return bool(frappe.flags.commera_swiss_post) or APP in frappe.get_installed_apps()


def get_settings():
	return frappe.get_single(SETTINGS_DOCTYPE)


def get_account(kind: str) -> frappe._dict | None:
	"""The account the shop uses: the one its settings name, else the ERP's first one."""
	accounts = [frappe._dict(account) for account in get_swiss_post().get_accounts(kind)]
	chosen = get_settings().get(f"{kind}_account")
	return next(
		(account for account in accounts if account.name == chosen), accounts[0] if accounts else None
	)


def require_account(kind: str) -> frappe._dict:
	account = get_account(kind)
	if not account:
		frappe.throw(_("Link your Swiss Post account first, in Settings → Shipping."))
	return account


def get_profile() -> str:
	"""The carrier's profile a Shipment links to. It stays off: Swiss Post makes labels here, and what the buyer pays comes
	from the shop's own delivery options and rules, so the checkout never asks it for a price."""
	if profile := frappe.db.get_value(PROFILE_DOCTYPE, {"provider_settings": SETTINGS_DOCTYPE}, "name"):
		return profile
	profile = frappe.new_doc(PROFILE_DOCTYPE)
	profile.update({"name": CARRIER, "provider_settings": SETTINGS_DOCTYPE, "enabled": 0})
	profile.insert(ignore_permissions=True)
	return profile.name


# -- parcels --------------------------------------------------------------------------------------------------------------


def describe_service(service: str) -> dict:
	texts = {
		ECONOMY: (ECONOMY, _("Delivered in 2 working days")),
		PRIORITY: (PRIORITY, _("Delivered the next working day")),
		BULKY_ECONOMY: (
			_("Bulky goods, Economy"),
			_("More than 100 × 60 × 60 cm, delivered in 2 working days"),  # noqa: RUF001
		),
		BULKY_PRIORITY: (
			_("Bulky goods, Priority"),
			_("More than 100 × 60 × 60 cm, delivered the next working day"),  # noqa: RUF001
		),
		MOON: (_("Swiss-Express Moon"), _("Delivered the next day before 9 a.m., on Saturdays too")),
	}
	title, blurb = texts[service]
	return {
		"code": service,
		"title": title,
		"blurb": blurb,
		"mark": MARKS.get(service, ""),
		"main": service in MAIN_SERVICES,
	}


def get_own_prices() -> dict:
	return frappe.parse_json(get_settings().own_prices or "{}")


def get_price_tiers(service: str) -> list[dict]:
	"""What a parcel costs up to each weight: the merchant's own price when he wrote one, else the public price."""
	own = get_own_prices().get(service) or {}
	return [
		{"up_to": up_to, "public": price, "price": flt(own.get(cstr(cint(up_to))) or price, 2)}
		for up_to, price in get_swiss_post().get_public_prices(service)
	]


def describe_option(option: str) -> str:
	return {"si": _("Signature"), "fra": _("Fragile"), "man": _("Manual processing")}[option]


def get_parcel_price(service: str, kilos: float, options=()) -> float:
	tier = next((tier for tier in get_price_tiers(service) if flt(kilos) <= tier["up_to"]), None)
	if not tier:
		frappe.throw(
			_("{0} carries no parcel of {1} kg.").format(describe_service(service)["title"], flt(kilos))
		)
	supplements = get_swiss_post().get_supplements()
	return flt(tier["price"] + sum(supplements[option] for option in options), 2)


# -- stamps ---------------------------------------------------------------------------------------------------------------


def get_stamps(account: str, *, fresh: bool = False) -> list[dict]:
	"""The stamps for a letter in Switzerland, the cheapest first."""
	stamps = [
		{
			"code": f"{STAMP_SERVICE}{row['product_number']}",
			"number": cint(row["product_number"]),
			"name": cstr(row["product_name"]).strip(),
			"price": flt(row["price"], 2),
			"up_to": flt(row["max_weight"]) / 1000,
			"tracked": bool(row["tracked"]),
			"delivery": row["delivery"],
			"size": row["size_din"],
			"bulk": bool(row["bulk"]),
		}
		for row in get_swiss_post().get_stamps(account, fresh=fresh)
		if row["domestic"]
	]
	return sorted(stamps, key=lambda stamp: (stamp["price"], stamp["number"]))


def suggest_stamps(stamps: list[dict], kilos: float) -> list[str]:
	"""The codes shown first for a weight: the cheapest stamp of each kind of delivery, those with a number before the
	others. A stamp of a bulk mailing is never suggested: one letter cannot carry it."""
	cheapest = {}
	for stamp in stamps:
		if stamp["up_to"] >= flt(kilos) and not stamp["bulk"]:
			cheapest.setdefault(stamp["delivery"], stamp)
	tracked = [stamp["code"] for stamp in cheapest.values() if stamp["tracked"]]
	untracked = [stamp["code"] for stamp in cheapest.values() if not stamp["tracked"]]
	return tracked[:SUGGESTED_TRACKED] + untracked[:SUGGESTED_UNTRACKED]


def is_stamp(service: str | None) -> bool:
	return cstr(service).startswith(STAMP_SERVICE)


def get_stamp(account: str, service: str, *, fresh: bool = False) -> dict:
	stamp = next((stamp for stamp in get_stamps(account, fresh=fresh) if stamp["code"] == service), None)
	if not stamp:
		frappe.throw(
			_(
				"This stamp is no longer in Swiss Post's catalogue. Open the window again to choose another one."
			)
		)
	return stamp


def get_parcel_recipient(destination: dict) -> str:
	"""Who receives the parcel, on the one line its label has for a name: shipping/utils.py reads it on the address."""
	return cstr(destination.get("contact_name")).strip()


def get_recipient(destination: dict) -> dict:
	"""The address a stamp prints, from what a shipment gives its carrier (shipping/utils.py). It cuts a name at 35 characters:
	the company has its own line."""
	company = cstr(destination.get("company_name")).strip()
	return {
		"recipient_company": company,
		"recipient_name": get_parcel_recipient(destination).removeprefix(f"{company}, "),
		"recipient_street": destination.get("line1"),
		"recipient_zip": destination.get("pincode"),
		"recipient_city": destination.get("city"),
		"recipient_country": destination.get("country"),
	}


# -- booking --------------------------------------------------------------------------------------------------------------


def book_label(shipment: dict) -> dict:
	"""Makes the label a Shipment asks for (its `label` details), in the words of commera/shipping/shipment.py."""
	details = frappe.parse_json(shipment.get("label") or "{}")
	if not details:
		frappe.throw(_("Make this label from the order in Commera, where its size and options are chosen."))
	return book_stamp(shipment, details) if is_stamp(details["service"]) else book_parcel(shipment, details)


def book_parcel(shipment: dict, details: dict) -> dict:
	answer = get_swiss_post().make_parcel_label(
		require_account(PARCEL).name,
		shipment["reference"],
		details,
		get_parcel_recipient(shipment["destination"]),
	)
	if not answer.get("success"):
		refuse(answer)
	return {
		"order_ref": answer["tracking_number"] or shipment["reference"],
		"shipment_ref": answer["tracking_number"],
		"awb": format_ident_code(answer["tracking_number"]),
		"tracking_url": get_tracking_url(answer["tracking_number"]),
		"carrier": CARRIER,
		"label_url": answer["pdf_url"],
		"cost_amount": details["price"],
		"cost_currency": CURRENCY,
		"status": "Label made",
	}


def book_stamp(shipment: dict, details: dict) -> dict:
	if details.get("asked_at"):
		frappe.throw(
			_("This stamp was already asked for. Look at your WebStamp account before you order another one.")
		)
	account = require_account(STAMP)
	stamp = {
		"number": cint(details["service"].removeprefix(STAMP_SERVICE)),
		"name": details["title"],
		"price": details["price"],
	}
	label_format = get_swiss_post().get_label_format()
	keep_asked_stamp(shipment["reference"], details)
	answer = get_swiss_post().order_stamp(
		account.name,
		stamp,
		get_recipient(shipment["destination"]),
		reference=shipment["order_reference"],
		shipment=shipment["reference"],
		label_format=label_format,
	)
	if not answer.get("success"):
		if answer.get("uncertain"):
			frappe.throw(
				_(
					"Swiss Post did not answer in time, and the stamp may have been charged. Look at your WebStamp account"
					" before you order it again."
				),
				StampUncertainError,
			)
		forget_asked_stamp(shipment["reference"])
		refuse(answer)
	booking = {
		"order_ref": answer["order_id"] or answer["order_name"],
		"shipment_ref": answer["order_name"],
		"awb": format_ident_code(answer.get("tracking_number")),
		"tracking_url": get_tracking_url(answer.get("tracking_number")),
		"carrier": CARRIER,
		"label_url": answer.get("label_url") or answer["stamp_url"],
		"cost_amount": flt(answer.get("price")) or stamp["price"],
		"cost_currency": CURRENCY,
		"status": "Stamp ordered",
	}
	keep_charged_stamp(shipment["reference"], booking)
	return booking


def keep_asked_stamp(shipment: str, details: dict):
	"""Said before Swiss Post is asked: a request that dies while it waits leaves its trace, and no other one orders the stamp
	a second time (shipping/waiting_labels.py, is_unanswered_stamp)."""
	asked = {**details, "asked_at": cstr(now_datetime())}
	frappe.db.set_value(
		"Shipment",
		shipment,
		"custom_label_details",
		frappe.as_json(asked, indent=None),
		update_modified=False,
	)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the trace outlives this request


def forget_asked_stamp(shipment: str):
	"""Swiss Post refused, so it charged nothing: the parcel has no label again."""
	drop_shipment(frappe.get_doc("Shipment", shipment))
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the refusal undoes the request, not what it had already kept


def give_up_stamp(shipment):
	"""The merchant looked at WebStamp for a stamp that never came back: its parcel can get another label."""
	asked_at = frappe.parse_json(shipment.custom_label_details)["asked_at"]
	if time_diff_in_seconds(now_datetime(), get_datetime(asked_at)) < LONGEST_ANSWER_SECONDS:
		frappe.throw(_("Swiss Post may still answer. Wait two minutes, then look at your WebStamp account."))
	drop_shipment(shipment)


def drop_shipment(shipment):
	shipment.flags.ignore_permissions = True
	shipment.flags.dropping_stamp = True
	shipment.cancel()
	shipment.db_set("custom_shipment_status", "Cancelled")
	logs = {"reference_doctype": "Shipment", "reference_docname": shipment.name, "status": "Queued"}
	frappe.db.set_value("Integration Request", logs, "status", "Failed")


def keep_charged_stamp(shipment: str, booking: dict):
	"""The stamp is charged from here on: whatever fails next must neither lose it nor order a second one."""
	frappe.db.set_value(
		"Shipment",
		shipment,
		{
			"custom_order_ref": booking["order_ref"],
			"shipment_id": booking["shipment_ref"],
			"awb_number": booking["awb"],
			"tracking_url": booking["tracking_url"],
			"carrier": booking["carrier"],
			"custom_label_url": booking["label_url"],
			"shipment_amount": booking["cost_amount"],
			"custom_cost_currency": booking["cost_currency"],
			"custom_shipment_status": "Ready To Ship",
		},
		update_modified=False,
	)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- a charged stamp outlives a failure of the rest of the request


def refuse(answer: dict):
	frappe.throw(describe_refusal(answer), LabelRefusedError)


def describe_refusal(answer: dict) -> str:
	"""In Swiss Post's own words when it gave some."""
	message = cstr(answer.get("reason") or answer.get("message")).strip()
	return _("Swiss Post refuses this label: {0}").format(message)


def get_tracking_url(number: str | None) -> str | None:
	return TRACKING_PAGE.format(re.sub(r"\W", "", number)) if number else None


def format_return_licence(licence: str | None) -> str | None:
	"""99.01.000567, as Swiss Post writes it: the ERP keeps its last eight digits."""
	digits = cstr(licence)
	return f"99.{digits[:2]}.{digits[2:]}" if digits else None


def read_ident_code(typed: str | None) -> str | None:
	"""The number of a parcel, scanned or typed with its dots; None for anything else."""
	digits = re.sub(r"[.\s]", "", cstr(typed))
	return digits if IDENT_CODE.fullmatch(digits) else None


def format_ident_code(number: str | None) -> str | None:
	"""99.00.000000.00000000, as Swiss Post prints it."""
	if match := IDENT_CODE.fullmatch(cstr(number)):
		return ".".join(match.groups())
	return cstr(number) or None
