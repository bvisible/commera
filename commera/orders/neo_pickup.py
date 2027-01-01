# //// Neoffice — added file (no upstream equivalent).
"""An order its buyer collects in store: no parcel. « Ready » is a draft Delivery Note at the pickup place, which
receives what it lacks from the other stocks; handing over submits that note and may collect the money (till.py)."""

import frappe
from erpnext.stock.stock_balance import get_reserved_qty, update_bin_qty
from erpnext.stock.stock_ledger import is_negative_stock_allowed
from frappe import _
from frappe.query_builder.functions import Coalesce
from frappe.utils import cint, cstr, flt, now, now_datetime, round_based_on_smallest_currency_fraction

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_b2b.offline import PICKUP
from commera.emails import notifications
from commera.localization.formatter import email_money
from commera.orders import erp_delivery, till
from commera.orders.invoicing import book_order_payment, get_order_due
from commera.orders.neo_lifecycle import is_pickup
from commera.orders.packages import log_fulfilment_event, payable_total, read_order_packages, units_text
from commera.orders.payments import can_record_payment, require_payment_permission
from commera.orders.picking import (
	build_delivery_note_for_picks,
	delete_draft_package_dn,
	lock_sales_order,
	resolve_picks_against_order,
	sync_default_warehouse,
	validate_package_dn,
	validate_packing_slip_edits,
)
from commera.orders.status import update_sales_order_ecommerce_status
from commera.pickup_places import describe_place
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session
from commera.refunds import is_cancelled
from commera.webshop_catalog import supply
from commera.webshop_catalog.sources import get_shop_warehouse
from commera.webshop_catalog.stock import get_leaf_warehouses

READY_EMAIL = "order_ready_for_pickup"
PERSON_FIELD, PHONE_FIELD = "commera_pickup_person", "commera_pickup_phone"
MAX_NOTE_LENGTH = 500
# Paid when the goods are collected, unless it was paid since.
PAID_THERE = (PICKUP, COD_PAYMENT_MODE)


def require_pickup(order):
	if not is_pickup(order):
		frappe.throw(_("This order is delivered, not collected in store."))


def require_waiting(order):
	"""Its buyer may cancel while the merchant's window is open: said in words of a pickup, not of a parcel."""
	require_pickup(order)
	if is_cancelled(order):
		frappe.throw(_("This order was cancelled. Refresh the order."))
	if order.docstatus != 1:
		frappe.throw(_("Confirm this order before preparing it."))


# ---- what the merchant's page shows --------------------------------------------------------------------------------------------------------


def describe_pickup(order, packages: list[dict], unfulfilled: list[dict]) -> dict | None:
	"""What the page of an order says of its pickup; None for an order that is delivered."""
	if not is_pickup(order):
		return None
	place = describe_place(order.get("custom_store"))
	waiting = [row for row in unfulfilled if row.get("qty")]
	return {
		"place": place,
		"person": get_person(order),
		"phone": cstr(order.get(PHONE_FIELD)),
		"email": notifications.get_order_recipient(order),
		"email_is_on": notifications.is_customer_email_enabled(READY_EMAIL),
		"stock": describe_stock(order, waiting) if waiting and cint(order.docstatus) == 1 else {},
		"pays_there": order.get("custom_ecommerce_payment_mode") in PAID_THERE,
	}


def get_person(order) -> str:
	return cstr(order.get(PERSON_FIELD)) or cstr(order.get("customer_name") or order.get("customer"))


def describe_stock(order, unfulfilled: list[dict]) -> dict[str, dict]:
	"""{order line: what the pickup place holds for it, and what the shop's other stocks could send}, for the lines still to prepare."""
	doc = frappe.get_doc("Sales Order", order.name)
	needs = read_needs(doc, {cstr(row["so_detail"]): flt(row["qty"]) for row in unfulfilled})
	stocks, described = Stocks(doc, get_place(doc), needs), {}
	for need in needs:
		stock = stocks.describe(need)
		# A bundle says its scarcest part.
		known = described.get(need.so_detail)
		if known is None or stock["here"] < known["here"]:
			described[need.so_detail] = stock
	return described


# ---- where the goods are -------------------------------------------------------------------------------------------------------------------


def get_place(order) -> str | None:
	"""The warehouse of the pickup place, when this order's goods can be moved there: it is in use, in the order's company."""
	filters = {
		"name": order.get("custom_store") or "",
		"disabled": 0,
		"is_group": 0,
		"company": order.company,
	}
	return frappe.db.get_value("Warehouse", filters, "name")


def read_needs(order, selected: dict[str, float]) -> list[frappe._dict]:
	"""The stock items behind the selected lines, a bundle as its parts, in stock units, each with where the order holds it: {warehouse: units}."""
	arrived_in = {name: held.places for name, held in supply.read_line_supply(order.name).items()}
	needs = []
	for row in order.items:
		qty = flt(selected.get(cstr(row.name)))
		if not qty:
			continue
		parts = [part for part in order.get("packed_items") or [] if part.parent_detail_docname == row.name]
		if parts:
			for part in parts:
				share = flt(part.qty) * qty / flt(row.qty)
				homes = {part.warehouse or row.warehouse: share}
				needs.append(_need(row, part.item_code, part.item_name, share, homes))
		else:
			units = qty * (flt(row.conversion_factor) or 1)
			homes = arrived_in.get(cstr(row.name)) or {row.warehouse: units}
			needs.append(_need(row, row.item_code, row.item_name, units, homes))
	return [need for need in needs if frappe.get_cached_value("Item", need.item_code, "is_stock_item")]


def _need(row, item_code: str, item_name: str, qty: float, homes: dict[str, float]) -> frappe._dict:
	return frappe._dict(
		so_detail=cstr(row.name), item_code=item_code, item_name=item_name or item_code, qty=qty, homes=homes
	)


# Orders whose lines ERPNext does not count in `Bin.reserved_qty` (stock_balance.get_reserved_qty).
RESTING = ("On Hold", "Closed")


class Stocks:
	"""What is on the shelves for the `needs` of an order, as they take from it one after the other."""

	def __init__(self, order, place: str | None, needs: list):
		self.order, self.place = order, place
		self.chosen: dict[str, dict[str, float]] = {}
		for need in needs:
			lines = self.chosen.setdefault(need.item_code, {})
			lines[need.so_detail] = lines.get(need.so_detail, 0) + need.qty
		self.free: dict[tuple, float] = {}
		self.taken: dict[tuple, float] = {}

	def get_free(self, item_code: str, warehouse: str, held: float = 0) -> float:
		"""The units a line may take there, less those an earlier one took: the ones it holds (`held`), whoever else waits for that stock, or those
		nobody waits for."""
		free = self.read(item_code, warehouse, False)
		if held:
			free = max(free, min(self.read(item_code, warehouse, True), held))
		return max(free, 0)

	def read(self, item_code: str, warehouse: str, is_home: bool) -> float:
		key = (item_code, warehouse, is_home)
		if key not in self.free:
			self.free[key] = read_free(item_code, warehouse, self.chosen.get(item_code), is_home)
		return self.free[key] - self.taken.get((item_code, warehouse), 0)

	def lock(self, needs: list):
		"""Two people may promise the same last unit at the same moment. The second one waits here, and is refused: his request read the shelves
		before the first one was done, which the stamp left on them says."""
		warehouses = {self.place, *(name for need in needs for name, _held in self.get_others(need))}
		filters = {
			"item_code": ["in", sorted({need.item_code for need in needs}) or [""]],
			"warehouse": ["in", sorted(warehouses)],
		}
		seen = dict(frappe.get_all("Bin", filters=filters, fields=["name", "modified"], as_list=True))
		with latest_committed_reads():
			locked = frappe.db.get_values(
				"Bin", filters, ["name", "modified"], order_by="name", for_update=True
			)
		if any(seen.get(name) != modified for name, modified in locked):
			frappe.throw(
				_("The stock of these goods has just changed. Check the list, then confirm again."),
				title=_("Stock Changed"),
			)
		for name, _modified in locked:
			frappe.db.set_value("Bin", name, "modified", now(), update_modified=False)

	def take(self, item_code: str, warehouse: str, qty: float, held: float) -> float:
		taken = min(self.get_free(item_code, warehouse, held), qty)
		self.taken[(item_code, warehouse)] = self.taken.get((item_code, warehouse), 0) + taken
		return taken

	def get_others(self, need) -> list[tuple[str, float]]:
		"""(warehouse, the units the line holds there), where those the place lacks may come from: its own first."""
		elsewhere = {home: held for home, held in need.homes.items() if home and home != self.place}
		homes = [(name, held) for home, held in elsewhere.items() for name in get_leaf_warehouses(home)]
		shop = get_shop_warehouse()
		known = {self.place, *(name for name, _held in homes)}
		others = [name for name in (get_leaf_warehouses(shop) if shop else []) if name not in known]
		same_company = set(
			frappe.get_all(
				"Warehouse",
				filters={"name": ["in", others or [""]], "company": self.order.company, "disabled": 0},
				pluck="name",
			)
		)
		return [*homes, *((name, 0) for name in others if name in same_company)]

	def plan_all(self, needs: list) -> list[frappe._dict]:
		"""The plan of each need, in their order. What the place holds for a line is counted first: another line would take these units, and that
		line could find none anywhere else."""
		here_first = sorted(needs, key=lambda need: not need.homes.get(self.place))
		plans = {id(need): self.plan(need) for need in here_first}
		return [plans[id(need)] for need in needs]

	def plan(self, need) -> frappe._dict:
		"""How `need` gets to the place: `here`, the units it already holds, `moves`, [(warehouse, units)], and `short`, those nobody has."""
		if not self.place:
			return frappe._dict(need=need, here=need.qty, moves=[], short=0)
		here = self.take(need.item_code, self.place, need.qty, need.homes.get(self.place, 0))
		missing, moves = flt(need.qty - here, 6), []
		for warehouse, held in self.get_others(need):
			if missing <= 0:
				break
			if taken := self.take(need.item_code, warehouse, missing, held):
				moves.append((warehouse, taken))
				missing = flt(missing - taken, 6)
		if missing > 0 and is_negative_stock_allowed(item_code=need.item_code):
			here, missing = here + missing, 0
		return frappe._dict(need=need, here=here, moves=moves, short=missing)

	def describe(self, need) -> dict:
		if not self.place:
			home, held = next(iter(need.homes.items()))
			here = self.get_free(need.item_code, home, held)
			return {"here": here, "place": supply.read_stock_label(home), "elsewhere": []}
		here = self.get_free(need.item_code, self.place, need.homes.get(self.place, 0))
		elsewhere = []
		if here < need.qty:
			for warehouse, held in self.get_others(need):
				if qty := self.get_free(need.item_code, warehouse, held):
					elsewhere.append({"qty": qty, "label": supply.read_stock_label(warehouse)})
		return {"here": here, "place": supply.read_stock_label(self.place), "elsewhere": elsewhere}


def read_free(item_code: str, warehouse: str, chosen: dict | None = None, is_home: bool = False) -> float:
	"""The units on hand less what order lines are promised, each line once: the larger of its reservation and of what is set aside for it.
	`chosen`: {line: units} asked for, no rivals of themselves. Where a line is held (`is_home`), those only waiting there are not rivals."""
	chosen = chosen or {}
	held = frappe.db.get_value(
		"Bin", {"item_code": item_code, "warehouse": warehouse}, ["actual_qty", "reserved_qty"]
	)
	actual, ordered = (flt(value) for value in held or (0, 0))
	promised = read_set_aside(item_code, warehouse)
	for line, qty in read_reserved(item_code, warehouse).items():
		promised[line] = max(promised.get(line, 0), qty - chosen.get(line, 0))
	if is_home:
		return actual - sum(promised.values())
	# ERPNext already counts in `ordered` the lines held here, with what is set aside for them.
	here = read_lines_held_in(item_code, warehouse, list(promised))
	rivals = ordered - read_own_demand(item_code, warehouse, chosen)
	return actual - rivals - sum(qty for line, qty in promised.items() if line not in here)


def read_own_demand(item_code: str, warehouse: str, chosen: dict[str, float]) -> float:
	"""The part of `Bin.reserved_qty` the chosen units are, counted as ERPNext counts it (stock_balance.get_reserved_qty)."""
	if not chosen:
		return 0
	rows = frappe.get_all(
		"Sales Order Item",
		filters={"name": ["in", list(chosen)], "docstatus": 1, "delivered_by_supplier": 0, "qty": [">", 0]},
		fields=[
			"name",
			"parent",
			"item_code",
			"warehouse",
			"stock_qty",
			"qty",
			"delivered_qty",
			"returned_qty",
		],
	)
	if not rows or frappe.db.get_value("Sales Order", rows[0].parent, "status") in RESTING:
		return 0
	leaves_returns_out = frappe.db.get_single_value(
		"Selling Settings", "dont_reserve_sales_order_qty_on_sales_return"
	)
	parts: dict[str, float] = {}
	for part in frappe.get_all(
		"Packed Item",
		filters={
			"parenttype": "Sales Order",
			"parent_detail_docname": ["in", [row.name for row in rows]],
			"item_code": item_code,
			"warehouse": warehouse,
		},
		fields=["parent_detail_docname", "qty"],
	):
		parts[part.parent_detail_docname] = parts.get(part.parent_detail_docname, 0) + flt(part.qty)
	demand = 0
	for row in rows:
		is_here = row.item_code == item_code and row.warehouse == warehouse
		units = parts.get(row.name, 0) + (flt(row.stock_qty) if is_here else 0)
		done = flt(row.delivered_qty) + (flt(row.returned_qty) if leaves_returns_out else 0)
		demand += min(units * max(flt(row.qty) - done, 0) / flt(row.qty), chosen[row.name])
	return demand


def read_reserved(item_code: str, warehouse: str) -> dict[str, float]:
	"""{order line: units of a Stock Reservation Entry still to deliver}."""
	reserved: dict[str, float] = {}
	for row in frappe.get_all(
		"Stock Reservation Entry",
		filters={
			"item_code": item_code,
			"warehouse": warehouse,
			"docstatus": 1,
			"status": supply.OPEN_RESERVATION,
		},
		fields=["voucher_detail_no", "reserved_qty", "delivered_qty"],
	):
		line = cstr(row.voucher_detail_no)
		reserved[line] = reserved.get(line, 0) + flt(row.reserved_qty) - flt(row.delivered_qty)
	return reserved


def read_set_aside(item_code: str, warehouse: str) -> dict[str, float]:
	"""{order line: units already in the hands of whoever prepares it}, on the draft of a package or of a pickup."""
	note, line, part = (
		frappe.qb.DocType(name) for name in ("Delivery Note", "Delivery Note Item", "Packed Item")
	)
	lines = frappe.qb.from_(line).select(line.so_detail, line.stock_qty)
	parts = (
		frappe.qb.from_(part)
		.join(line)
		.on(line.name == part.parent_detail_docname)
		.select(line.so_detail, part.qty)
	)
	aside: dict[str, float] = {}
	for query, row in ((lines, line), (parts, part)):
		rows = (
			query.join(note)
			.on(note.name == row.parent)
			.where((row.parenttype == "Delivery Note") & (row.item_code == item_code))
			.where((row.warehouse == warehouse) & (note.docstatus == 0) & (note.is_return == 0))
			.where(Coalesce(note.custom_fulfilment_status, "") == "Processing")
		).run()
		for so_detail, qty in rows:
			aside[cstr(so_detail)] = aside.get(cstr(so_detail), 0) + flt(qty)
	return aside


def read_lines_held_in(item_code: str, warehouse: str, lines: list[str]) -> set[str]:
	"""Those `Bin.reserved_qty` counts there: ERPNext leaves out the lines of an order on hold or closed."""
	if not lines:
		return set()
	here = {"item_code": item_code, "warehouse": warehouse, "parenttype": "Sales Order"}
	rows = [
		*frappe.get_all("Sales Order Item", {**here, "name": ["in", lines]}, ["name", "parent"]),
		*frappe.get_all(
			"Packed Item",
			{**here, "parent_detail_docname": ["in", lines]},
			["parent_detail_docname as name", "parent"],
		),
	]
	resting = {"name": ["in", [row.parent for row in rows] or [""]], "status": ["in", RESTING]}
	left_out = set(frappe.get_all("Sales Order", resting, pluck="name"))
	return {row.name for row in rows if row.parent not in left_out}


# ---- ready ---------------------------------------------------------------------------------------------------------------------------------


def preview_ready(sales_order: str, items=None, note: str | None = None) -> dict:
	"""What « Ready » will do, before it is done: each line and where it comes from, and the e-mail that leaves."""
	order = frappe.get_doc("Sales Order", sales_order)
	require_waiting(order)
	selected, _ratio = resolve_picks_against_order(order, items)
	needs = read_needs(order, selected)
	plans: dict[str, list] = {}
	for plan in Stocks(order, get_place(order), needs).plan_all(needs):
		plans.setdefault(plan.need.so_detail, []).append(plan)
	lines = [
		{
			"so_detail": detail,
			"qty": qty,
			"moves": [
				{"qty": moved, "label": supply.read_stock_label(warehouse)}
				for plan in plans.get(detail, [])
				for warehouse, moved in plan.moves
			],
			"short": max((plan.short for plan in plans.get(detail, [])), default=0),
		}
		for detail, qty in selected.items()
	]
	recipient = notifications.get_order_recipient(order)
	is_on = notifications.is_customer_email_enabled(READY_EMAIL)
	email = {"to": recipient, "is_on": is_on}
	if recipient and is_on:
		email.update(preview_email(order, selected, note))
	return {"lines": lines, "email": email}


def preview_email(order, selected: dict[str, float], note: str | None) -> dict:
	"""The words the buyer will read, in their language; `html` when the merchant wrote this e-mail himself: it says what he wrote."""
	from frappe.translate import print_language

	setting = notifications.get_customer_email_setting(READY_EMAIL)
	with print_language(order.language):
		context = notifications.get_order_context(order)
		add_ready_context(context, order, describe_ready(order, selected, note, is_written=False))
		pickup = context["pickup"]
		hours = (pickup["place"] or {}).get("hours") or {}
		return {
			"first_name": context["first_name"],
			"heading": pickup["heading"],
			"intro": pickup["intro"],
			"address": ", ".join((pickup["place"] or {}).get("lines") or []),
			"week": hours.get("week") or [],
			"closures": [_("{0}: closed").format(day) for day in hours.get("closures") or []],
			"due": _("To pay in store: {0}.").format(pickup["due_text"]) if pickup["due_text"] else "",
			"html": notifications.render_customer_email(
				READY_EMAIL, {**context, "language": frappe.local.lang}
			)["html"]
			if setting and setting.email_template
			else None,
		}


def mark_ready(sales_order: str, items=None, note: str | None = None) -> dict:
	"""Set the selected goods aside at the pickup place, bringing there what it lacks, and tell the buyer."""
	frappe.has_permission("Sales Order", doc=sales_order, ptype="read", throw=True)
	frappe.has_permission("Delivery Note", ptype="create", throw=True)

	order = lock_sales_order(sales_order)
	require_waiting(order)
	selected, ratio = resolve_picks_against_order(order, items)
	place = get_place(order)
	bring_to_place(order, selected, place)

	dn = build_delivery_note_for_picks(order, selected, ratio)
	dn.custom_fulfilment_status = "Processing"
	if place:
		for row in dn.items:
			row.warehouse = place
		sync_default_warehouse(dn)
	dn.insert()
	if place and any(part.warehouse != place for part in dn.get("packed_items") or []):
		for part in dn.packed_items:
			part.warehouse = place
		dn.save()

	recipient = notify_buyer(order, dn, note)
	units = units_text(sum(selected.values()))
	text = (
		_("Order ready · {0} · email sent to {1}").format(units, recipient)
		if recipient
		else _("Order ready · {0} · no email sent").format(units)
	)
	log_fulfilment_event(order.name, text, "lucide-store", detail=clean_note(note) or None)
	update_sales_order_ecommerce_status(order.name)
	return {"delivery_note": dn.name, "notified": bool(recipient), "email": recipient}


def bring_to_place(order, selected: dict[str, float], place: str | None):
	"""Transfer to the pickup place what it lacks, and let the order hold these goods there."""
	if not place:
		return
	needs = read_needs(order, selected)
	stocks = Stocks(order, place, needs)
	stocks.lock(needs)
	plans = stocks.plan_all(needs)
	if short := [plan for plan in plans if plan.short > 0.0001]:
		frappe.throw(
			" ".join(
				[
					*(
						_("{0}: {1} to set aside, {2} available.").format(
							plan.need.item_name,
							supply.as_count(plan.need.qty),
							supply.as_count(plan.need.qty - plan.short),
						)
						for plan in short
					),
					_("Receive the goods or correct the stock, then mark the order ready again."),
				]
			),
			title=_("Not Enough Stock"),
		)
	released = release_reservations(order, {need.so_detail for need in needs}, place)
	if moves := [(plan.need, warehouse, qty) for plan in plans for warehouse, qty in plan.moves]:
		transfer(order, moves, place)
	hold_at_place(order, selected, place)
	reserve_again(released, needs, place)


def transfer(order, moves: list[tuple], place: str):
	"""The right to prepare a delivery was asked by mark_ready: bringing its goods to the counter is a part of it, not a right on the stock."""
	entry = frappe.new_doc("Stock Entry")
	entry.update(
		{
			"stock_entry_type": "Material Transfer",
			"purpose": "Material Transfer",
			"company": order.company,
			"remarks": _("For the pickup of order {0}").format(order.name),
		}
	)
	for need, warehouse, qty in moves:
		entry.append(
			"items", {"item_code": need.item_code, "qty": qty, "s_warehouse": warehouse, "t_warehouse": place}
		)
	entry.flags.ignore_permissions = True
	entry.insert()
	entry.submit()


def release_reservations(order, lines: set[str], place: str) -> list:
	"""ERPNext refuses to move the goods it reserves for a line, or to deliver them from another warehouse: what it holds elsewhere than at the
	place is released, then held again where the goods are (reserve_again)."""
	from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import (
		cancel_stock_reservation_entries,
	)

	names = frappe.get_all(
		"Stock Reservation Entry",
		filters={
			"voucher_type": "Sales Order",
			"voucher_no": order.name,
			"voucher_detail_no": ["in", list(lines)],
			"warehouse": ["!=", place],
			"docstatus": 1,
			"status": supply.OPEN_RESERVATION,
		},
		pluck="name",
	)
	entries = [frappe.get_doc("Stock Reservation Entry", name) for name in names]
	if names:
		with system_user_session():
			cancel_stock_reservation_entries(sre_list=names, notify=False)
	return entries


def reserve_again(entries: list, needs: list, place: str):
	"""What is set aside is held at the place, what is left of the line where it was. Serial numbers and batches are not reserved again: the
	draft note is what holds these goods."""
	for need in needs:
		wanted = need.qty - read_reserved(need.item_code, place).get(need.so_detail, 0)
		wanted += read_set_aside(need.item_code, place).get(need.so_detail, 0)
		for entry in entries:
			if entry.voucher_detail_no != need.so_detail or entry.reservation_based_on != "Qty":
				continue
			left = flt(entry.reserved_qty) - flt(entry.delivered_qty)
			taken = min(left, max(wanted, 0))
			wanted -= taken
			# With nothing held at the place, ERPNext would refuse to deliver the line from there.
			if not taken or _reserve(entry, place, taken):
				_reserve(entry, entry.warehouse, left - taken)


def _reserve(entry, warehouse: str, qty: float) -> bool:
	from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import (
		get_available_qty_to_reserve,
	)

	qty = min(qty, flt(get_available_qty_to_reserve(entry.item_code, warehouse)))
	if qty <= 0.0001:
		return False
	with system_user_session():
		again = frappe.copy_doc(entry)
		again.update(
			{
				"docstatus": 0,
				"status": "Draft",
				"warehouse": warehouse,
				"reserved_qty": qty,
				"delivered_qty": 0,
			}
		)
		again.insert()
		again.submit()
	return True


def hold_at_place(order, selected: dict[str, float], place: str):
	"""The order's own reservation (what ERPNext counts as reserved) follows a line once all that is left of it is at the place. A line prepared
	in part keeps it where the rest is: the shop then sells too few for a moment, never too many."""
	_packages, unfulfilled = read_order_packages(order.name, order.items, for_update=True)
	left = {row["so_detail"]: flt(row["qty"]) for row in unfulfilled}
	touched = set()
	for row in order.items:
		detail = cstr(row.name)
		if flt(selected.get(detail)) < left.get(detail, 0) or detail not in selected:
			continue
		parts = [part for part in order.get("packed_items") or [] if part.parent_detail_docname == row.name]
		for line in (row, *parts):
			if line.warehouse != place:
				touched.update({(line.item_code, line.warehouse), (line.item_code, place)})
				frappe.db.set_value(line.doctype, line.name, "warehouse", place, update_modified=False)
	for item_code, warehouse in touched:
		if warehouse and frappe.get_cached_value("Item", item_code, "is_stock_item"):
			update_bin_qty(item_code, warehouse, {"reserved_qty": get_reserved_qty(item_code, warehouse)})


def undo_ready(sales_order: str, delivery_note: str) -> dict:
	"""« No longer ready »: the lines are to prepare again. The goods stay at the place, where they are."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="delete", throw=True)
	order = lock_sales_order(sales_order)
	dn = read_ready_note(order, delivery_note)
	validate_packing_slip_edits(dn, unpacking=True)
	units = units_text(sum(flt(row.qty) for row in dn.items))
	delete_draft_package_dn(dn)
	log_fulfilment_event(
		order.name, _("No longer ready · {0} to prepare again").format(units), "lucide-undo-2"
	)
	update_sales_order_ecommerce_status(order.name)
	return {"undone": True}


def read_ready_note(order, delivery_note: str):
	require_pickup(order)
	dn = validate_package_dn(order.name, delivery_note)
	if dn.docstatus != 0:
		frappe.throw(_("These items were already handed over. Refresh the order."))
	return dn


# ---- the e-mail ----------------------------------------------------------------------------------------------------------------------------


def clean_note(note: str | None) -> str:
	note = cstr(note).strip()
	if len(note) > MAX_NOTE_LENGTH:
		frappe.throw(_("The note is too long: {0} characters at most.").format(MAX_NOTE_LENGTH))
	return note


def notify_buyer(order, dn, note: str | None = None) -> str | None:
	"""Tell the buyer their order waits for them. The goods are ready whether the e-mail leaves or not: its address, or None."""
	recipient = notifications.get_order_recipient(order)
	if not recipient or not notifications.is_customer_email_enabled(READY_EMAIL):
		return None
	if not frappe.flags.mute_emails and not notifications.EmailAccount.find_outgoing():
		return None
	selected = {cstr(row.so_detail): flt(row.qty) for row in dn.items}
	visit = describe_ready(order, selected, note)
	frappe.db.savepoint("ready_email")
	try:
		notifications.send_order_email(READY_EMAIL, order, [recipient], visit)
	except Exception:
		frappe.db.rollback(save_point="ready_email")
		frappe.log_error(
			"Ready for pickup email failed", reference_doctype="Delivery Note", reference_name=dn.name
		)
		return None
	return recipient


def resend_ready_email(sales_order: str, delivery_note: str) -> dict:
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="write", throw=True)
	order = lock_sales_order(sales_order)
	dn = read_ready_note(order, delivery_note)
	recipient = notify_buyer(order, dn)
	if not recipient:
		frappe.throw(
			_(
				"The email did not leave: check the customer's address, and that this email is on in the settings."
			)
		)
	log_fulfilment_event(order.name, _("Pickup email sent again to {0}").format(recipient), "lucide-mail")
	return {"email": recipient}


def describe_ready(order, selected: dict[str, float], note: str | None, is_written: bool = True) -> dict:
	"""What this e-mail is about: the goods `selected`, whether the rest comes later (`partial`), and what to pay for all that waits at the
	place. `is_written`: the goods are on their draft note already."""
	packages, unfulfilled = read_order_packages(order.name, order.items)
	waiting = dict(selected) if not is_written else {}
	for package in packages:
		if package["status"] == "in_progress":
			for line in package["lines"]:
				detail = cstr(line["so_detail"])
				waiting[detail] = waiting.get(detail, 0) + line["qty"]
	left = sum(flt(row["qty"]) for row in unfulfilled) - (0 if is_written else sum(selected.values()))
	partial = left > 0.0001
	due = get_order_due(order) if order.custom_ecommerce_payment_mode in PAID_THERE else 0
	return {
		"selected": selected,
		"note": clean_note(note),
		"partial": partial,
		"due": get_share(order, waiting, due) if partial else due,
	}


def get_share(order, quantities: dict[str, float], due: float) -> float:
	"""What to ask for a part of an order: its share of the total, never more than what is left to pay."""
	worth = sum(flt(row.amount) * quantities.get(cstr(row.name), 0) / flt(row.qty) for row in order.items)
	share = worth / (flt(order.total) or 1) * payable_total(order)
	return min(due, round_based_on_smallest_currency_fraction(share, order.currency))


def add_ready_context(context: dict, sales_order, event_data: dict):
	"""What the « ready » e-mail says beyond the order itself: the place, its hours, what is ready, what is left to pay (`describe_ready`).
	The preview of the e-mails in the settings gives no visit: the whole order is ready."""
	place = describe_place(sales_order.custom_store) or {}
	whole = {cstr(row.name): flt(row.qty) for row in sales_order.items}
	visit = (
		event_data
		if event_data.get("selected")
		else describe_ready(sales_order, whole, event_data.get("note"), is_written=False)
	)
	selected, partial, due = visit["selected"], visit["partial"], visit["due"]
	order = context["order"]
	ready = [
		{
			**item,
			"qty": supply.as_count(selected[cstr(row.name)]),
			**_share(item, selected[cstr(row.name)] / flt(row.qty)),
		}
		for row, item in zip(sales_order.items, order["line_items"], strict=True)
		if selected.get(cstr(row.name))
	]
	context["pickup"] = {
		"heading": _get_heading(context["first_name"], partial),
		"intro": _get_intro(place, sales_order.name, partial),
		"place": place,
		"items": ready,
		"partial": partial,
		"due_text": email_money(due, sales_order.currency) if due > 0 else "",
		"note": cstr(visit.get("note")),
	}


def _get_heading(first_name: str, partial: bool) -> str:
	if partial:
		text = _("{0}, part of your order is ready.") if first_name else _("Part of your order is ready.")
	else:
		text = _("{0}, your order is ready.") if first_name else _("Your order is ready.")
	return text.format(first_name)


def _get_intro(place: dict, number: str, partial: bool) -> str:
	waits = _("It is waiting for you at {0}.").format(place["title"]) if place else ""
	rest = _("We'll email you again when the rest is ready.") if partial else ""
	return " ".join(
		part for part in (waits, _("Show this number when you arrive: {0}.").format(number), rest) if part
	)


def _share(item: dict, share: float) -> dict:
	return {
		"amount": item["amount"] * share,
		"was_amount": item["was_amount"] * share if item["was_amount"] else None,
	}


# ---- handed over ---------------------------------------------------------------------------------------------------------------------------


def read_counter(sales_order: str, delivery_note: str | None = None) -> dict:
	"""What the window of the handover needs, read when it opens: what is left to pay, what to ask for now, and the tills that can take it."""
	order = frappe.get_doc("Sales Order", sales_order)
	order.check_permission("read")
	dn = None
	if delivery_note:
		dn = frappe.get_doc("Delivery Note", delivery_note)
		dn.check_permission("read")
		if any(cstr(row.against_sales_order) != order.name for row in dn.items):
			frappe.throw(_("Package {0} does not belong to order {1}.").format(delivery_note, sales_order))
	due = get_order_due(order)
	can_collect = due > 0 and can_record_payment(order.name)
	return {
		"currency": order.currency,
		"total": payable_total(order),
		"due": due,
		"to_collect": get_amount_to_collect(order, dn, due) if dn else due,
		"can_collect": can_collect,
		"tills": till.read_tills(order.company, order.currency) if can_collect else None,
	}


def get_amount_to_collect(order, dn, due: float) -> float:
	"""The whole balance when the buyer takes the last of the order, else the share of what he takes, never more than the balance."""
	packages, unfulfilled = read_order_packages(order.name, order.items)
	if due <= 0 or not (
		unfulfilled or any(row["id"] != dn.name and row["status"] == "in_progress" for row in packages)
	):
		return due
	taken: dict[str, float] = {}
	for row in dn.items:
		taken[cstr(row.so_detail)] = taken.get(cstr(row.so_detail), 0) + flt(row.qty)
	return get_share(order, taken, due)


def hand_over(sales_order: str, delivery_note: str, payment: dict | None = None) -> dict:
	"""The buyer leaves with the goods: the stock goes out of the place, and the money he gives is booked with it, or nothing is.
	`payment`: `amount`, `method`, `expected_due` and what the till needs (`till.read_answer`)."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="submit", throw=True)
	if payment:
		require_payment_permission(sales_order)
	order = lock_sales_order(sales_order)
	dn = read_ready_note(order, delivery_note)
	if payment:
		book_order_payment(
			order.name, payment["amount"], payment["method"], payment.get("expected_due"), payment
		)

	now = now_datetime()
	dn.update(
		{"custom_fulfilment_status": "Delivered", "custom_fulfilled_at": now, "custom_delivered_at": now}
	)
	erp_delivery.write_mode(dn)  # its order may have been placed before it was said
	dn.save()
	supply.refuse_short_stock(dn)
	dn.submit()
	erp_delivery.note_handed_over(dn, now, get_person(order))
	units = units_text(sum(flt(row.qty) for row in dn.items))
	log_fulfilment_event(
		order.name, _("Handed over to {0} · {1}").format(get_person(order), units), "lucide-hand-coins"
	)
	update_sales_order_ecommerce_status(order.name)
	return {"delivery_note": dn.name, "collected": flt(payment["amount"]) if payment else 0}


def undo_hand_over(sales_order: str, delivery_note: str) -> dict:
	"""A handover marked by mistake: the goods are back at the place, to prepare again. The money received is not touched: it is refunded
	from the order, if it must be."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="cancel", throw=True)
	order = lock_sales_order(sales_order)
	require_pickup(order)
	dn = validate_package_dn(order.name, delivery_note)
	if dn.docstatus != 1:
		frappe.throw(_("These items were not handed over. Refresh the order."))
	units = units_text(sum(flt(row.qty) for row in dn.items))
	dn.cancel()
	log_fulfilment_event(
		order.name, _("Handover undone · {0} to prepare again").format(units), "lucide-undo-2"
	)
	update_sales_order_ecommerce_status(order.name)
	return {"undone": True}


# ---- when the order is placed --------------------------------------------------------------------------------------------------------------


def hold_goods_at_the_place(order, method=None):
	"""Sales Order before_insert: each line is reserved at the pickup place when it holds enough of it, else where it is; « Ready » brings it.
	Goods still to come from a supplier stay where they are awaited."""
	if not is_pickup(order) or not (place := get_place(order)):
		return
	awaited = get_supplier_warehouses(order)
	stocks: dict[str, float] = {}
	for row in order.items:
		if row.warehouse == place or row.warehouse in awaited or row.get("delivered_by_supplier"):
			continue
		if not frappe.get_cached_value("Item", row.item_code, "is_stock_item"):
			continue
		if row.item_code not in stocks:
			stocks[row.item_code] = read_free(row.item_code, place)
		qty = flt(row.qty) * (flt(row.conversion_factor) or 1)
		if stocks[row.item_code] >= qty:
			stocks[row.item_code] -= qty
			row.warehouse = place


def get_supplier_warehouses(order) -> set[str]:
	from commera.webshop_catalog import sources

	engine = sources.get_engine()
	if not engine:
		return set()
	warehouses = {row.warehouse for row in order.items if row.warehouse}
	return {
		name for name in warehouses if (engine.get_source_for_warehouse(name) or {}).get("is_supplier_source")
	}
