# //// Neoffice — added file (no upstream equivalent).
"""What a pickup place tells who comes: its address, its hours (Neoffice's `opening_hours`, or its own, the closures
stay the business's), and when an order placed now is ready: hours of opening are counted, days from one day on."""

import datetime
from itertools import pairwise

import frappe
from babel.dates import format_interval, format_skeleton, get_day_names
from frappe import _
from frappe.permissions import has_user_permission
from frappe.utils import cint, cstr, get_time, now_datetime

from commera import doctype_owner
from commera.localization import street
from commera.platform.roles import is_commera_admin
from commera.shipping.pickup import PICKUP_ADDRESS_FIELDS, get_directions_url, get_pickup_addresses
from commera.webshop_catalog.quantities import get_reader_locale

HOURS_SETTINGS = "Opening Hours Settings"
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
PLACE_FIELDS = (
	"name",
	"warehouse_name",
	"commera_pickup_delay",
	"commera_pickup_instructions",
	"commera_pickup_own_hours",
	"commera_pickup_hours",
)
DAY = 24 * 60
# What the merchant chooses from, in minutes. 0: no promise is made.
DELAYS = (0, 30, 60, 120, 240, DAY, 2 * DAY, 3 * DAY, 5 * DAY, 7 * DAY)
HORIZON_DAYS = 21
CLOSURES_WITHIN_DAYS = 14
# A time is promised on the half hour: 10:42 is a figure nobody can hold.
ROUND_TO = 30


def get_engine():
	"""The module that reads the opening hours of Neoffice, or None on a site without it."""
	if "neoffice_theme" not in frappe.get_installed_apps() or not doctype_owner.is_doctype_loadable(
		HOURS_SETTINGS
	):
		return None
	from neoffice_theme.opening_hours import engine

	return engine


def read_places(warehouses: list[str]) -> dict[str, frappe._dict]:
	if not warehouses:
		return {}
	rows = frappe.get_all("Warehouse", filters={"name": ["in", warehouses]}, fields=list(PLACE_FIELDS))
	return {row.name: row for row in rows}


def describe_places(warehouses: list[str], now: datetime.datetime | None = None) -> dict[str, dict]:
	"""{warehouse: what a person reads of it}: its name, its address, its phone, its hours, its instructions, and `promise`, when an order
	placed now can be collected."""
	now = now or now_datetime()
	places, addresses = read_places(warehouses), get_pickup_addresses(warehouses)
	described = {}
	for name, place in places.items():
		address = addresses.get(name) or frappe._dict()
		sched = read_schedule(place)
		described[name] = {
			"id": name,
			"title": cstr(address.get("address_title") or place.warehouse_name or name),
			**{
				field: cstr(address.get(field) or "")
				for field in (
					"address_line1",
					"address_line2",
					"city",
					"state",
					"pincode",
					"country",
					"phone",
				)
			},
			"lines": street.get_address_lines(address) if address else [],
			"directions_url": get_directions_url(address.get("custom_store_location")) or None,
			"instructions": cstr(place.commera_pickup_instructions).strip(),
			"hours": describe_hours(sched, now),
			"promise": describe_promise(cint(place.commera_pickup_delay), sched, now),
		}
	return described


def describe_place(warehouse: str | None, now: datetime.datetime | None = None) -> dict | None:
	return describe_places([warehouse], now).get(warehouse) if warehouse else None


# ---- what the merchant sets ----------------------------------------------------------------------------------------------------------------


def describe_settings(warehouses: list[str]) -> dict:
	"""Each place's choices, and the week of Neoffice it may follow."""
	engine = get_engine()
	business = engine.schedule() if engine else None
	return {
		"business_week": describe_week(business) if business and business.configured else [],
		"has_business_hours": bool(engine),
		"can_open_business_hours": doctype_owner.is_doctype_loadable(HOURS_SETTINGS)
		and bool(frappe.has_permission(HOURS_SETTINGS, "read")),
		"weekdays": [{"value": weekday, "label": name_weekday(weekday)} for weekday in WEEKDAYS],
		"delays": [
			{"value": delay, "label": write_delay(delay) if delay else _("Not announced")} for delay in DELAYS
		],
		"places": {
			name: {
				"delay": cint(place.commera_pickup_delay),
				"instructions": cstr(place.commera_pickup_instructions),
				"own_hours": bool(cint(place.commera_pickup_own_hours)),
				"hours": read_own_hours(place),
				"summary": write_summary(place, engine, business),
			}
			for name, place in read_places(warehouses).items()
		},
	}


def write_summary(place, engine, business) -> str:
	"""« Ready in 2 hours · Neoffice hours »."""
	delay = cint(place.commera_pickup_delay)
	said = [_("Ready in {0}").format(write_delay(delay)) if delay > 0 else _("No preparation time")]
	if engine and cint(place.commera_pickup_own_hours):
		said.append(_("hours of this place"))
	elif engine:
		said.append(_("Neoffice hours") if business.configured else _("no opening hours"))
	return " · ".join(said)


def open_place(warehouse: str):
	"""The warehouse as whoever runs the shop may save it here. Its record is the ERP's, which an Item Manager alone writes: the shop's
	own admin, who reads it, saves its pickup place through the actions that call this, and nothing else of it."""
	warehouse_doc = frappe.get_doc("Warehouse", warehouse)
	warehouse_doc.check_permission("read")
	warehouse_doc.flags.ignore_permissions = is_commera_admin()
	return warehouse_doc


def is_unchanged(address, values: dict) -> bool:
	"""The form sends the address with the hours: one nobody touched is not written, and stays the company's when it is."""
	if not address:
		return False
	shown = {**address, "address_line1": street.get_street_line(address)}
	# No title sent: the address keeps its own.
	sent = [name for name in PICKUP_ADDRESS_FIELDS if name != "address_title" or values.get(name)]
	return all(_plain(values.get(fieldname)) == _plain(shown.get(fieldname)) for fieldname in sent)


def _plain(value):
	"""A pin is GeoJSON, as a text or parsed; one that cannot be read is compared as it is."""
	if isinstance(value, str) and value.lstrip().startswith("{"):
		try:
			value = frappe.parse_json(value)
		except ValueError:
			return value.strip()
	return value if isinstance(value, dict) else cstr(value).strip()


def leave_shared_address(warehouse_doc, address):
	"""The address this person may change for the place, None for a new one. Shared with a company, a customer or another warehouse, it says
	where they are too: who may not write it gives the place an address of its own, and the shared one keeps every word."""
	if not address or not is_commera_admin():
		return address
	address_doc = frappe.get_doc("Address", address.name)
	if address_doc.has_permission("write"):
		return address
	if not has_user_permission(address_doc):
		raise frappe.PermissionError
	if is_of_the_place(address_doc, warehouse_doc):
		return address
	link = {"parenttype": "Address", "parent": address.name}
	frappe.db.delete("Dynamic Link", {**link, "link_doctype": "Warehouse", "link_name": warehouse_doc.name})
	frappe.clear_document_cache("Address", address.name)
	return None


def open_address(address_doc, warehouse_doc):
	"""As `open_place`, for an address that is this place's and nobody else's; its street line was typed with the house number."""
	if street.keeps_house_number():
		address_doc.set(street.HOUSE_NUMBER_FIELD, "")
	if is_of_the_place(address_doc, warehouse_doc) and has_user_permission(address_doc):
		address_doc.flags.ignore_permissions = warehouse_doc.flags.ignore_permissions


def is_of_the_place(address_doc, warehouse_doc) -> bool:
	return {(link.link_doctype, link.link_name) for link in address_doc.links} == {
		("Warehouse", warehouse_doc.name)
	}


def write_settings(warehouse_doc, values: dict):
	"""Put the merchant's choices on the place; its caller saves it. A choice not given stays."""
	if "delay" in values:
		delay = cint(values["delay"])
		if delay not in DELAYS:
			frappe.throw(_("Choose a preparation time from the list."))
		warehouse_doc.commera_pickup_delay = delay
	if "instructions" in values:
		warehouse_doc.commera_pickup_instructions = cstr(values["instructions"]).strip()
	if "hours" in values:
		warehouse_doc.commera_pickup_hours = frappe.as_json(validate_hours(values["hours"]), indent=None)
	if "own_hours" in values:
		warehouse_doc.commera_pickup_own_hours = cint(values["own_hours"])
	if cint(warehouse_doc.commera_pickup_own_hours) and not read_own_hours(warehouse_doc):
		frappe.throw(_("Enter the opening hours of this place, or follow those of Neoffice."))


# ---- the hours -----------------------------------------------------------------------------------------------------------------------------


def read_schedule(place) -> frappe._dict | None:
	"""The place's week and the business's closures, or None when nobody typed any hours."""
	engine = get_engine()
	if not engine:
		return None
	settings = engine.get_settings()
	if cint(place.commera_pickup_own_hours):
		settings = frappe._dict(settings.as_dict())
		settings.hours = read_own_hours(place)
	sched = engine.schedule(settings)
	return sched if sched.configured else None


def read_own_hours(place) -> list[frappe._dict]:
	return [frappe._dict(row) for row in frappe.parse_json(place.commera_pickup_hours or "[]")]


def validate_hours(rows) -> list[dict]:
	"""The periods of a week as they are kept, sorted; refused when one ends before it starts, or overlaps the one before."""
	clean = []
	for row in frappe.parse_json(rows or "[]"):
		weekday = cstr(row.get("weekday"))
		if weekday not in WEEKDAYS:
			frappe.throw(_("Choose a day of the week."))
		try:
			opens, closes = get_time(row.get("opens")), get_time(row.get("closes"))
		except Exception:
			opens = closes = None
		if opens is None or closes is None:
			frappe.throw(_("Enter an opening and a closing time for {0}.").format(name_weekday(weekday)))
		if closes <= opens:
			frappe.throw(
				_("{0}: the closing time comes after the opening time.").format(name_weekday(weekday))
			)
		clean.append(
			{"weekday": weekday, "opens": opens.strftime("%H:%M"), "closes": closes.strftime("%H:%M")}
		)
	clean.sort(key=lambda row: (WEEKDAYS.index(row["weekday"]), row["opens"]))
	for before, after in pairwise(clean):
		if before["weekday"] == after["weekday"] and after["opens"] < before["closes"]:
			frappe.throw(_("{0}: two opening periods overlap.").format(name_weekday(after["weekday"])))
	return clean


def describe_hours(sched, now) -> dict | None:
	if not sched:
		return None
	engine = get_engine()
	status = engine.status_at(now, sched=sched)
	return {
		"is_open": bool(status.is_open),
		"now": describe_status(status, now),
		"week": describe_week(sched),
		"next_days": describe_next_days(sched, now),
		"closures": describe_closures(sched, now),
	}


def describe_status(status, now) -> str:
	if status.is_open:
		return _("Open until {0}").format(write_time(status.closes_at))
	if not status.next_opening:
		return _("Closed at the moment")
	day, time = status.next_opening.date(), write_time(status.next_opening)
	if day == now.date():
		return _("Opens today at {0}").format(time)
	if day == now.date() + datetime.timedelta(days=1):
		return _("Opens tomorrow at {0}").format(time)
	return _("Opens on {0} at {1}").format(write_day(day), time)


def describe_week(sched) -> list[dict]:
	"""The week in as few lines as it takes: days that follow each other with the same hours share one. A closed day is left out."""
	groups = []
	for index in range(7):
		periods = sched.periods.get(index) or []
		if not periods:
			continue
		if groups and groups[-1][1] == index - 1 and groups[-1][2] == periods:
			groups[-1][1] = index
		else:
			groups.append([index, index, periods])
	return [
		{"days": write_weekdays(first, last), "text": write_periods(periods)}
		for first, last, periods in groups
	]


def describe_next_days(sched, now) -> list[dict]:
	"""Today, and the next day the place opens."""
	engine, today = get_engine(), now.date()
	days = [{"day": _("Today"), "text": write_periods(engine.periods_on(today, sched)) or _("Closed")}]
	for offset in range(1, HORIZON_DAYS):
		day = today + datetime.timedelta(days=offset)
		if periods := engine.periods_on(day, sched):
			days.append(
				{
					"day": _("Tomorrow") if offset == 1 else write_day(day, first_word=True),
					"text": write_periods(periods),
				}
			)
			break
	return days


def describe_closures(sched, now) -> list[str]:
	"""The days to come the place would be open and is not, those that follow each other as one."""
	first, last = now.date(), now.date() + datetime.timedelta(days=CLOSURES_WITHIN_DAYS)
	closed = [
		day
		for day in (first + datetime.timedelta(days=offset) for offset in range((last - first).days + 1))
		if any(closure.from_date <= day <= closure.to_date for closure in sched.closures)
	]
	runs = []
	for day in closed:
		if runs and runs[-1][1] == day - datetime.timedelta(days=1):
			runs[-1][1] = day
		else:
			runs.append([day, day])
	locale = get_reader_locale()
	return [
		format_skeleton("MMMMd", start, locale=locale)
		if start == end
		else format_interval(start, end, "MMMd", locale=locale)
		for start, end in runs
	]


# ---- when an order can be collected --------------------------------------------------------------------------------------------------------


def describe_promise(delay: int, sched, now) -> dict | None:
	"""When an order placed now is ready, and until when it can be collected that day. None when the merchant gave no preparation time."""
	if delay <= 0:
		return None
	if not sched:
		return {"at": None, "text": _("Ready in {0}").format(write_delay(delay)), "until": ""}
	ready = get_ready_time(now, delay, sched)
	if not ready:
		return None
	engine, day, time = get_engine(), ready.date(), write_time(ready)
	if day == now.date():
		text = _("Ready today from {0}").format(time)
	elif day == now.date() + datetime.timedelta(days=1):
		text = _("Ready tomorrow from {0}").format(time)
	else:
		text = _("Ready on {0} from {1}").format(write_day(day), time)
	left = [period for period in engine.periods_on(day, sched) if engine.end_of(day, *period) > ready]
	until = ""
	if len(left) == 1:
		until = _("open until {0}").format(write_time(left[0][1]))
	elif left:
		until = _("open {0}").format(write_periods(left))
	return {"at": cstr(ready), "text": text, "until": until}


def get_ready_time(now, delay: int, sched) -> datetime.datetime | None:
	"""`delay` minutes of open time after `now`; from a day on, that many days, then the first moment the place is open."""
	if delay >= DAY:
		return _first_open_moment(_round_up(now + datetime.timedelta(minutes=delay)), sched)
	left = datetime.timedelta(minutes=delay)
	for start, end in _open_periods(now, sched):
		if start + left <= end:
			ready = _round_up(start + left)
			return ready if ready < end else _first_open_moment(end, sched)
		left -= end - start
	return None


def _open_periods(now, sched):
	"""The stretches the place is open from `now` on, the one under way cut to what is left of it."""
	engine = get_engine()
	# From yesterday: a night that started then may still be going.
	for offset in range(-1, HORIZON_DAYS + 1):
		day = now.date() + datetime.timedelta(days=offset)
		for opens, closes in engine.periods_on(day, sched):
			start, end = datetime.datetime.combine(day, opens), engine.end_of(day, opens, closes)
			if end > now:
				yield max(start, now), end


def _first_open_moment(moment, sched):
	return next((start for start, _end in _open_periods(moment, sched)), None)


def _round_up(moment: datetime.datetime) -> datetime.datetime:
	whole = moment.replace(second=0, microsecond=0)
	if whole < moment:
		whole += datetime.timedelta(minutes=1)
	return whole + datetime.timedelta(minutes=-whole.minute % ROUND_TO)


# ---- the words -----------------------------------------------------------------------------------------------------------------------------


def write_time(value) -> str:
	value = get_time(value)
	return f"{value.hour}:{value.minute:02d}"


def write_periods(periods) -> str:
	return ", ".join(
		_("{0} to {1}", context="Opening hours").format(write_time(opens), write_time(closes))
		for opens, closes in periods
	)


def name_weekday(weekday: str) -> str:
	return _capitalize(get_day_names("wide", locale=get_reader_locale())[WEEKDAYS.index(weekday)])


def write_weekdays(first: int, last: int) -> str:
	names = get_day_names("wide", locale=get_reader_locale())
	if first == last:
		return _capitalize(names[first])
	if last == first + 1:
		return _("{0} and {1}", context="Weekdays").format(_capitalize(names[first]), names[last])
	return _("{0} to {1}", context="Weekdays").format(_capitalize(names[first]), names[last])


def write_day(day, first_word: bool = False) -> str:
	text = format_skeleton("MMMEd", day, locale=get_reader_locale())
	return _capitalize(text) if first_word else text


def write_delay(minutes: int) -> str:
	minutes = cint(minutes)
	if minutes and minutes % DAY == 0:
		days = minutes // DAY
		return _("1 day") if days == 1 else _("{0} days").format(days)
	if minutes and minutes % 60 == 0:
		hours = minutes // 60
		return _("1 hour") if hours == 1 else _("{0} hours").format(hours)
	return _("{0} minutes").format(minutes)


def _capitalize(text: str) -> str:
	return text[:1].upper() + text[1:]
