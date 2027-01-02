import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder.functions import IfNull  # //// Neoffice — see clear_ordered_cart
from frappe.utils import create_batch
from frappe.utils.data import add_days, cint, cstr, flt, get_datetime, now_datetime

from commera import guest_gates, shop  # //// Neoffice — several shops (shop.py), a cart that is a request
from commera.analytics import carts as cart_records  # //// Neoffice — each cart counted once
from commera.catalog.stock import get_available_stocks
from commera.checkout.delivery_settings import get_free_delivery
from commera.checkout.guest import (
	clear_guest_cart_cookie,
	get_guest_cart_key,
	get_guest_cart_name,
	is_guest,
	set_guest_cart_cookie,
)
from commera.checkout.prices import get_document_market
from commera.checkout.quotation import get_open_cart_quotation_meta
from commera.checkout.stock import MAX_CART_LINES, validate_stock_available
from commera.checkout.summary import get_charge_summary
from commera.checkout.taxes import get_estimated_gst
from commera.commera_loyalty.buyer import get_loyalty_block  # //// Neoffice
from commera.commera_loyalty.cart import apply_card_code, drop_card_code, get_card_states  # //// Neoffice
from commera.commera_loyalty.points import get_net_after_points  # //// Neoffice
from commera.commera_loyalty.product import (  # //// Neoffice
	add_card_worths,
	check_card_line,
	get_unsold_cards,
)
from commera.discounts.allocations import get_allocations, get_price_discount_rows
from commera.discounts.cart_context import get_cart_context
from commera.discounts.codes import get_code_discount, normalize_code  # //// Neoffice — see shop_discount
from commera.discounts.document_shares import get_codes_given  # //// Neoffice
from commera.discounts.preview import get_preview_quotation
from commera.discounts.pricing import get_saving, select_discounts
from commera.discounts.selection import (
	Selection,
	get_discount,
	get_discount_codes,
	get_unmet_reason,
	get_unusable_code_reason,
	validate_new_discount_code,
)

# //// Neoffice — the engine left upstream's doctype.
from commera.discounts.shop_discount import SHIPPING, DiscountCodeError
from commera.events.outbox import fire_event, get_event_handlers
from commera.line_choices import check_line_choices  # //// Neoffice — see add_lines
from commera.localization.market_prices import MarketPrices
from commera.platform.db import latest_committed_reads
from commera.shipping.cart_delivery import describe_cart_delivery  # //// Neoffice
from commera.webshop_catalog import sources  # //// Neoffice — the store and the supplier stock
from commera.webshop_catalog.storefront import mark_on_request  # //// Neoffice

# Discount pricing slows down with every unit, so even an item that never runs out has a limit.
MAX_LINE_QUANTITY = 100
ABANDONED_GUEST_CART_DAYS = 30


def get_max_line_quantity() -> int:
	return cint(frappe.get_cached_doc("Commera Settings").max_cart_line_quantity) or MAX_LINE_QUANTITY


def on_doctype_update():
	# //// Neoffice — one cart per shopper and per shop (shop.py), no longer one per shopper.
	frappe.db.add_unique("Commera Cart", ["user", "shop"], constraint_name="unique_user_shop")


class CommeraCart(Document):
	def validate(self):
		if len(self.lines) > MAX_CART_LINES:
			frappe.throw(_("A cart holds at most {0} lines.").format(MAX_CART_LINES))
		max_line_quantity = get_max_line_quantity()
		for line in self.lines:
			if cint(line.qty) < 1:
				frappe.throw(_("Row {0}: the quantity must be at least 1.").format(line.idx))
			if cint(line.qty) > max_line_quantity:
				frappe.throw(_("You can add at most {0} of an item.").format(max_line_quantity))
			attributes = parse_attributes(line.attributes)
			line.attributes = frappe.as_json(attributes, indent=None) if attributes else None
		self.validate_shop()  # //// Neoffice
		# //// Neoffice — `user` is no longer unique on its own: an empty one stays NULL, or guests would collide.
		self.user = self.user or None
		self.validate_gift_card_recipients()
		self.validate_stock()

	def before_save(self):
		self.revision = cint(self.revision) + 1

	def validate_shop(self):
		# //// Neoffice — several shops: a product this shop does not sell is not added to its cart.
		previous = self.get_doc_before_save()
		known = {row.item_code for row in previous.lines} if previous else set()
		shop.refuse_unsold([line.item_code for line in self.lines if line.item_code not in known])

	def validate_gift_card_recipients(self):
		"""Only a new or edited line needs a future send date: one that passed must not block other edits."""
		from commera.gift_cards.recipient import validate_gift_card_line_attributes

		previous = self.get_doc_before_save()
		saved = {get_line_identity(line) for line in previous.lines} if previous else set()
		unchanged = [line for line in self.lines if get_line_identity(line) in saved]
		changed = [line for line in self.lines if get_line_identity(line) not in saved]
		validate_gift_card_line_attributes(unchanged, require_future_window=False)
		validate_gift_card_line_attributes(changed, require_future_window=True)

	def validate_stock(self):
		# //// Neoffice — what is asked for may be more than there is: the merchant answers with a date.
		if guest_gates.has_request_cart():
			return
		# Only what grew: a line stock fell under since it was added must not block every other cart edit.
		previous = self.get_doc_before_save()
		# //// Neoffice — counted per source: the store cannot sell what only the supplier holds.
		previous_quantities = get_quantities_by_source(previous.lines) if previous else {}
		grown = {
			key: qty
			for key, qty in get_quantities_by_source(self.lines).items()
			if qty > previous_quantities.get(key, 0)
		}
		# //// Neoffice — each line is checked against its own stock (store or supplier).
		if grown:
			validate_stock_available(get_stock_entries(grown))

	def cap_at_stock(self):
		quantities = get_quantities_by_source(self.lines)  # //// Neoffice — per source
		warehouse = frappe.get_cached_value("Commera Settings", "Commera Settings", "ecommerce_warehouse")
		stock_by_item_code = get_available_stocks([item_code for item_code, _source in quantities], warehouse)
		for (item_code, source), qty in quantities.items():
			stock = stock_by_item_code.get(item_code, {})
			available = max(cint(sources.get_line_quantity(item_code, source, stock)), 0)  # //// Neoffice
			if not stock.get("unlimited") and qty > available:
				rows = [
					row
					for row in self.lines
					if row.item_code == item_code
					and (row.get("warehouse") or None) == source  # //// Neoffice
				]
				change_quantity_from_the_end(self, rows, available - qty)

	def cap_at_limits(self):
		"""Keep the cart within its line and quantity limits: lines past the limit go, newest first."""
		max_line_quantity = get_max_line_quantity()
		for row in self.lines:
			row.qty = min(cint(row.qty), max_line_quantity)
		self.lines = self.lines[:MAX_CART_LINES]

	def after_insert(self):
		# Most guest carts never reach checkout, so the event is only logged when an app listens for it.
		if get_event_handlers("cart_created"):
			fire_event("cart_created", self.doctype, self.name, data={"user": self.user})

	def on_update(self):
		cart_records.follow(self)  # //// Neoffice — the report of the carts reads its record, not the cart

	@property
	def version(self) -> str:
		return str(get_datetime(self.modified))

	def add_lines(self, lines: list[dict]):
		for line in lines:
			attributes = parse_attributes(line.get("attributes"))
			check_card_line(line["item_code"], attributes)  # //// Neoffice — the gift card names its amount
			# //// Neoffice — and a line that takes another app's choice names one it sells (line_choices.py)
			check_line_choices(line["item_code"], attributes)
			qty = cint(line.get("qty") or 1)
			selected = cint(line.get("selected", 1))
			same_lines = [
				row
				for row in self.lines
				if row.item_code == line["item_code"] and parse_attributes(row.attributes) == attributes
			]
			# //// Neoffice — one line per source of the product; see webshop_catalog/sources.py
			warehouse = sources.choose_warehouse(
				line["item_code"],
				qty,
				wanted=line.get("warehouse"),
				held=[row.get("warehouse") for row in same_lines],
			)
			# //// Neoffice — the same item from another stock is another line.
			existing_line = find_line_of_source(same_lines, warehouse)
			if existing_line:
				existing_line.warehouse = warehouse  # //// Neoffice
				existing_line.qty = cint(existing_line.qty) + qty
				existing_line.selected = cint(existing_line.selected) or selected
			else:
				self.append(
					"lines",
					{
						"item_code": line["item_code"],
						"qty": qty,
						"warehouse": warehouse,  # //// Neoffice
						"attributes": attributes,
						"selected": selected,
					},
				)

	def update_lines(self, lines: list[dict]):
		for line in lines:
			row = self.get_line(line["line_id"])
			if "attributes" in line:
				row.attributes = parse_attributes(line["attributes"])
			if "qty" in line:
				row.qty = cint(line["qty"])
		self.lines = [row for row in self.lines if cint(row.qty) > 0]

	def remove_lines(self, line_ids: list[str]):
		for line_id in line_ids:
			self.get_line(line_id)
		self.lines = [row for row in self.lines if row.name not in line_ids]

	def get_line(self, line_id: str):
		row = next((row for row in self.lines if row.name == line_id), None)
		if not row:
			frappe.throw(_("Cart line {0} was not found.").format(line_id), frappe.DoesNotExistError)
		return row

	def set_quantities(self, quantities: dict[str, int]) -> bool:
		changed = False
		for item_code in {row.item_code for row in self.lines} - set(quantities):
			self.lines = [row for row in self.lines if row.item_code != item_code]
			changed = True

		for item_code, qty in quantities.items():
			rows = [row for row in self.lines if row.item_code == item_code]
			delta = cint(qty) - sum(cint(row.qty) for row in rows)
			if not delta:
				continue
			changed = True
			if not rows:
				# //// Neoffice — a line that takes a choice is added from its page, which names the choice (line_choices.py)
				check_line_choices(item_code, None)
				warehouse = sources.choose_warehouse(item_code, cint(qty))  # //// Neoffice
				self.append("lines", {"item_code": item_code, "qty": cint(qty), "warehouse": warehouse})
				continue
			change_quantity_from_the_end(self, rows, delta)
		return changed

	def set_selection(self, selection: dict[str, bool]) -> bool:
		changed = False
		for row in self.lines:
			selected = cint(selection.get(row.item_code, 1))
			changed = changed or cint(row.selected) != selected
			# Set even when unchanged: a new line's None would take the field's default of 1 on insert.
			row.selected = selected
		return changed

	def get_selected_lines(self) -> list:
		return [row for row in self.lines if cint(row.selected)]

	def get_payable_lines(self, unavailable: set[str] | None = None) -> list:
		"""The ticked lines the current market has a price for."""
		if unavailable is None:
			unavailable = self.get_unavailable_items()
		return [row for row in self.get_selected_lines() if row.item_code not in unavailable]

	def get_unavailable_items(self) -> set[str]:
		unavailable = MarketPrices.current().get_unavailable([row.item_code for row in self.lines])
		return unavailable | get_unsold_cards(
			self.lines
		)  # //// Neoffice — a gift card the market cannot sell

	def move_to_market(self, market: str):
		"""Reprice in `market`. After a switch, a code that takes nothing off there is dropped; the
		priced cart lists it once more, with its reason."""
		# get(): a cart from before the market field was synced has no attribute.
		previous, self.market = self.get("market"), market
		if not previous or previous == market or (not self.discount_codes and not self.get("gift_cards")):
			return
		preview = self.get_quotation_preview()
		if self.discount_codes:
			states = get_code_states(preview)
			dropped = [{**state, "removed": True} for state in states if not state["applied"]]
			for state in dropped:
				self.remove_discount_code(state["code"])
			self.flags.dropped_codes = dropped
		if dropped_cards := preview.flags.get("dropped_gift_cards"):
			from commera.gift_cards.redemption import prune_cart_gift_cards

			prune_cart_gift_cards(self, dropped_cards)
			self.flags.dropped_gift_cards = list(dropped_cards)

	def add_discount_code(self, code: str):
		# //// Neoffice — a gift card goes in the same field, and pays beside the points (commera_loyalty)
		if apply_card_code(self, code):
			return
		self.custom_loyalty_points = 0  # //// Neoffice — a discount code takes the points' place
		codes = [applied_code for applied_code in get_discount_codes(self) if get_code_discount(applied_code)]
		preview = self.get_quotation_preview()
		# A code that does not combine still joins the cart: pricing keeps whichever saves the shopper more.
		code = validate_new_discount_code(code, codes, active_codes=[])
		if refusal := get_unusable_code_reason(preview, code):
			frappe.throw(refusal, DiscountCodeError)
		self.discount_codes = "\n".join([*codes, code])

	def remove_discount_code(self, code: str):
		if drop_card_code(self, code):  # //// Neoffice (commera_loyalty)
			return
		code = normalize_code(code)
		self.discount_codes = "\n".join(name for name in get_discount_codes(self) if name != code)

	def get_lines_by_item_code(self) -> dict[str, list]:
		lines_by_item_code = {}
		for row in self.get_selected_lines():
			lines_by_item_code.setdefault(row.item_code, []).append(row)
		return lines_by_item_code

	def get_priced_cart(self) -> dict:
		# Unticked and unavailable lines are priced on their own, without discounts.
		unavailable = self.get_unavailable_items()
		payable_lines = self.get_payable_lines(unavailable)
		quotation = self.get_quotation_preview(payable_lines)
		items_by_row = dict(zip([row.name for row in payable_lines], get_paid_items(quotation), strict=True))
		if other_lines := [row for row in self.lines if row.name not in items_by_row]:
			plain_quotation = get_preview_quotation(
				get_preview_lines(other_lines), user=self.user, flags={"commera_discounts": []}
			)
			items_by_row.update(
				zip([row.name for row in other_lines], get_paid_items(plain_quotation), strict=True)
			)

		from commera.gift_cards.checkout import has_gift_card_items, is_digital_only_doc

		summary = get_charge_summary(quotation)
		# //// Neoffice — read on the rows: the summary drops the VAT lines that take nothing
		inclusive = any(cint(row.included_in_print_rate) for row in quotation.taxes)
		# //// Neoffice — before tax, the points come off the net shown (commera_loyalty)
		cart_total = summary["total"] if inclusive else get_net_after_points(quotation)
		applied_gift_cards = summary["applied_gift_cards"]
		gift_card_total = summary["gift_card_total"]
		dropped_gift_cards = [
			*(quotation.flags.get("dropped_gift_cards") or []),
			*(self.flags.get("dropped_gift_cards") or []),
		]
		lines = [
			get_priced_line(row, items_by_row[row.name], row.item_code not in unavailable)
			for row in self.lines
		]
		add_card_worths(lines, items_by_row, quotation)  # //// Neoffice — what a gift card will hold
		mark_on_request(lines)  # //// Neoffice
		return {
			"name": self.name,
			"version": self.version,
			"revision": cint(self.revision),
			"attributes": parse_attributes(self.attributes),
			"market": self.market,
			"currency": quotation.currency,
			# //// Neoffice — the gift card is listed with the codes (commera_loyalty)
			"discount_codes": [
				*get_code_states(quotation),
				*get_card_states(self, quotation),
				*(self.flags.dropped_codes or []),
			],
			"applied_gift_cards": applied_gift_cards,
			**({"dropped_gift_cards": dropped_gift_cards} if dropped_gift_cards else {}),
			"automatic_discounts": get_automatic_discounts(quotation),
			"discounts": get_price_discount_rows(quotation),
			**get_loyalty_block(self, quotation),  # //// Neoffice — the shopper's points (commera_loyalty)
			"lines": lines,
			"subtotal": flt(quotation.total),
			# //// Neoffice — what the codes say, with their tax (discounts/allocations.py)
			"order_discount": get_codes_given(quotation),
			"total": cart_total,
			"gift_card_total": gift_card_total,
			# Gift cards also pay the tax an exclusive cart total leaves out.
			"amount_due": summary["amount_due"],
			"digital_only": is_digital_only_doc(quotation),
			"contains_gift_card": has_gift_card_items(quotation),
			**(
				{
					"items_total": summary["items_total"],
					"taxes": summary["taxes"],
					"tax_summary": summary["tax_summary"],
					# //// Neoffice — said in the cart as at the checkout
					"rounding_adjustment": summary["rounding_adjustment"],
				}
				if inclusive
				else {}
			),
			"estimated_tax": get_estimated_gst(quotation, get_document_market(quotation)),
			# //// Neoffice — with the lowest price of a delivery, before the buyer gives an address (cart_delivery.py)
			**describe_cart_delivery(quotation, get_free_delivery(quotation)),
		}

	def get_quotation_preview(self, lines: list | None = None):
		from commera.gift_cards.redemption import get_cart_gift_card_ids

		lines = self.get_payable_lines() if lines is None else lines
		card_ids = get_cart_gift_card_ids(self)
		fields = {**frappe.parse_json(self.plugin_fields or "{}"), "custom_cart_attributes": self.attributes}
		fields["custom_gift_card"] = self.get("custom_gift_card")  # //// Neoffice (commera_loyalty)
		fields["custom_loyalty_points"] = cint(self.get("custom_loyalty_points"))  # //// Neoffice
		return get_preview_quotation(
			get_preview_lines(lines),
			self.discount_codes,
			self.user,
			flags={
				"_commera_gift_card_ids": card_ids,
				"_commera_open_quotation": self.get_open_quotation_name() if card_ids else None,
			},
			fields=fields,
		)

	def get_open_quotation_name(self) -> str | None:
		"""This shopper's own checkout, whose pending payment may already reserve the applied gift cards."""
		if is_guest():
			return get_guest_cart_name(self.cart_key) if self.cart_key else None
		if self.user != frappe.session.user:
			return None
		quotation = get_open_cart_quotation_meta(["name"])
		return quotation.name if quotation else None

	def update_quotation(self, quotation):
		from commera.gift_cards.redemption import attach_cart_gift_cards

		# Split by attributes only while the qty still matches the ticked lines.
		lines_by_item_code = self.get_lines_by_item_code()
		items = []
		for item in quotation.items:
			lines = lines_by_item_code.get(item.item_code, [])
			row = {"item_code": item.item_code, "warehouse": item.warehouse}
			if len(lines) > 1 and sum(cint(line.qty) for line in lines) == cint(item.qty):
				items.extend(
					{
						**row,
						# //// Neoffice — each line is sold from its own source
						"warehouse": line.get("warehouse") or item.warehouse,
						"qty": line.qty,
						"custom_line_attributes": line.attributes,
					}
					for line in lines
				)
			else:
				if lines and lines[0].get("warehouse"):  # //// Neoffice
					row["warehouse"] = lines[0].get("warehouse")
				items.append(
					{**row, "qty": item.qty, "custom_line_attributes": lines[0].attributes if lines else None}
				)
		quotation.set("items", items)
		quotation.custom_discount_codes = self.discount_codes
		quotation.custom_cart_attributes = self.attributes
		quotation.custom_gift_card = self.get("custom_gift_card")  # //// Neoffice (commera_loyalty)
		quotation.custom_loyalty_points = cint(self.get("custom_loyalty_points"))  # //// Neoffice
		attach_cart_gift_cards(quotation, self)
		quotation.update(frappe.parse_json(self.plugin_fields or "{}"))

	def set_attributes(self, values: dict):
		attributes = {
			**parse_attributes(self.attributes),
			**{cstr(key): value for key, value in values.items()},
		}
		attributes = {key: cstr(value) for key, value in attributes.items() if value is not None}
		self.attributes = frappe.as_json(attributes, indent=None) if attributes else None

	def set_plugin_fields(self, values: dict):
		self.plugin_fields = frappe.as_json(
			{**frappe.parse_json(self.plugin_fields or "{}"), **values}, indent=None
		)


def get_line_identity(line) -> tuple[str, str]:
	return cstr(line.item_code), frappe.as_json(parse_attributes(line.attributes), indent=None)


def get_paid_items(quotation) -> list:
	"""The quotation's lines for the cart's own rows: an ERPNext pricing rule may add free items."""
	return [item for item in quotation.items if not item.is_free_item]


def get_preview_lines(rows: list) -> list[dict]:
	# //// Neoffice — a line's attributes price it too: the chosen amount of a gift card (commera_loyalty)
	return [
		{"item_code": row.item_code, "qty": row.qty, "custom_line_attributes": row.get("attributes")}
		for row in rows
	]


def get_quantities_by_item_code(rows: list) -> dict[str, int]:
	quantities = {}
	for row in rows:
		quantities[row.item_code] = quantities.get(row.item_code, 0) + cint(row.qty)
	return quantities


# //// Neoffice — the three functions below: a cart line is sold from a stock source
def get_quantities_by_source(rows: list) -> dict[tuple[str, str | None], int]:
	quantities = {}
	for row in rows:
		key = (row.item_code, row.get("warehouse") or None)
		quantities[key] = quantities.get(key, 0) + cint(row.qty)
	return quantities


def get_stock_entries(quantities: dict[tuple[str, str | None], int]) -> list[dict]:
	"""The quantities as the stock check reads them (api.cart.get_stock_shortfalls)."""
	return [
		{"variant": {"item_code": item_code}, "qty": qty, "warehouse": warehouse}
		for (item_code, warehouse), qty in quantities.items()
	]


def find_line_of_source(rows: list, warehouse: str | None):
	"""The line already on this source, else one that names none (added before the shop had sources)."""
	exact = next((row for row in rows if (row.get("warehouse") or None) == warehouse), None)
	return exact or next((row for row in rows if not warehouse or not row.get("warehouse")), None)


def change_quantity_from_the_end(cart, rows: list, delta: int):
	if delta > 0:
		rows[-1].qty = cint(rows[-1].qty) + delta
		return
	for row in reversed(rows):
		taken = min(cint(row.qty), -delta)
		row.qty = cint(row.qty) - taken
		delta += taken
	cart.lines = [row for row in cart.lines if cint(row.qty) > 0]


def get_code_states(quotation) -> list[dict]:
	codes = get_discount_codes(quotation)
	if not codes:
		return []
	applied = {(row["discount"], row.get("code")) for row in get_allocations(quotation)}
	cart = None
	selections = quotation.flags.get("_commera_selected_discounts")
	states = []
	for code in codes:
		discount_name = get_code_discount(code)
		discount = get_discount(discount_name) if discount_name else None
		is_applied = (discount_name, code) in applied
		reason = None
		if not is_applied:
			if cart is None:
				cart = get_cart_context(quotation)
			if selections is None:
				selections = select_discounts(cart)
			reason = get_code_reason(cart, code, selections)
		states.append(
			{
				"code": code,
				"title": discount.title if discount else code,
				"discount_class": discount.discount_class if discount else None,
				"applied": is_applied,
				"reason": reason,
				"removed": False,
			}
		)
	return states


def get_code_reason(cart, code: str, selections: list) -> str:
	if reason := get_unusable_code_reason(cart.doc, code):
		return reason
	return get_selection_reason(cart, Selection(get_discount(get_code_discount(code)), code), selections)


def get_selection_reason(cart, selection: Selection, selections: list) -> str:
	discount, code = selection.discount, selection.code
	if reason := get_unmet_reason(discount, cart):
		return reason
	if not discount.gives_anything(cart):
		if discount.discount_class == SHIPPING:
			return _("{0} does not cover the delivery option you chose.").format(discount.title)
		return _("Nothing in your cart qualifies for {0}.").format(discount.title)
	if discount.discount_class == SHIPPING and any(selection.code == code for selection in selections):
		return _("{0} comes off the delivery charge once you choose a delivery option.").format(
			discount.title
		)
	blocking = next((other for other in selections if not discount.can_combine_with(other.discount)), None)
	if blocking:
		label = blocking.code or blocking.discount.title
		own = [selection, *(s for s in selections if discount.can_combine_with(s.discount))]
		if flt(get_saving(cart, own), 2) < flt(get_saving(cart, selections), 2):
			return _("{0} doesn't combine with {1}, which saves you more.").format(discount.title, label)
		return _("{0} doesn't combine with {1}.").format(discount.title, label)
	return _("{0} cannot be combined with your other discounts.").format(discount.title)


def get_automatic_discounts(quotation) -> list[dict]:
	return [
		{"title": row["title"], "amount": row["amount"]}
		for row in get_allocations(quotation)
		if not row.get("code")
	]


def get_priced_line(row, item, available: bool) -> dict:
	return {
		"line_id": row.name,
		"item_code": row.item_code,
		"title": item.item_name,
		"qty": cint(row.qty),
		"selected": bool(cint(row.selected)),
		"warehouse": row.get("warehouse") or None,  # //// Neoffice
		"attributes": parse_attributes(row.attributes),
		"price": flt(item.price_list_rate),
		"rate": flt(item.rate),
		"code_discount": flt(item.custom_code_discount),
		"discount": item.custom_discount,
		"amount": flt(item.amount),
		"available": available,
	}


def parse_attributes(attributes) -> dict:
	attributes = frappe.parse_json(attributes) if attributes else {}
	if not isinstance(attributes, dict):
		frappe.throw(_("Line attributes must be a JSON object."))
	return {cstr(key): cstr(value) for key, value in attributes.items()}


# //// Neoffice — several shops: these two read the cart of one shop (shop.py).
def get_session_cart_meta(
	fields: list[str] | None = None, shop_name: str | None = None
) -> frappe._dict | None:
	"""Canonical lookup for the current guest or signed-in shopper's Commera Cart."""
	# //// Neoffice — a signed-in shopper keeps one cart per shop (shop.py).
	if shop_name is None:
		shop_name = shop.get_shop()
	if is_guest():
		filters = {"cart_key": get_guest_cart_key()}
	else:
		filters = {"user": frappe.session.user, "shop": shop_name or ["is", "not set"]}
	if is_guest() and not filters["cart_key"]:
		return None
	return frappe.db.get_value(
		"Commera Cart",
		filters,
		fields or ["name"],
		order_by="modified desc",
		as_dict=True,
	)


# //// Neoffice — see get_session_cart_meta.
def get_session_cart(
	create: bool = False, for_update: bool = True, shop_name: str | None = None
) -> CommeraCart | None:
	if meta := get_session_cart_meta(["name"], shop_name):
		return frappe.get_doc("Commera Cart", meta.name, for_update=for_update)
	if not create:
		return None

	cart = frappe.new_doc("Commera Cart")
	cart.shop = shop.get_shop() if shop_name is None else shop_name  # //// Neoffice
	if is_guest():
		cart.cart_key = set_guest_cart_cookie()
	else:
		cart.user = frappe.session.user
	return cart


def clear_ordered_cart(quotation, shopper: str | None):
	# modified is left alone so the next browser sync is not a version conflict; revision moves for set_lines.
	cart = frappe.qb.DocType("Commera Cart")
	if quotation.custom_guest_cart_key:
		condition = cart.cart_key == quotation.custom_guest_cart_key
	elif shopper:
		# //// Neoffice — only the cart of the shop the order was made in.
		stamp = shop.get_shop_of(quotation.get(shop.STAMP_FIELD))
		condition = (cart.user == shopper) & (IfNull(cart.shop, "") == stamp)
	else:
		return
	cart_name = frappe.qb.from_(cart).select(cart.name).where(condition).run(pluck=True)
	if not cart_name:
		return
	# The shopper's other tab may have changed the cart since this transaction began.
	with latest_committed_reads():
		# //// Neoffice — our gift card and the points leave the cart with the order too (commera_loyalty)
		frappe.qb.update(cart).set(cart.discount_codes, None).set(cart.gift_cards, None).set(
			cart.attributes, None
		).set(cart.custom_gift_card, None).set(cart.custom_loyalty_points, 0).set(
			cart.revision, cart.revision + 1
		).where(cart.name == cart_name[0]).run()
		cart_records.close(cart_name[0], quotation)  # //// Neoffice — it is ordered: the next one is another
		# The webhook can place the order while the shopper never comes back to sync the browser cart.
		remove_ordered_quantities(cart_name[0], quotation.get("items") or [])


def remove_ordered_quantities(cart_name: str, ordered_items):
	"""Take each ordered quantity off the ticked lines of its item, matching attributes first.
	Unticked lines were not ordered, and quantity added while the shopper paid stays."""
	# A locking read: a plain one sees the transaction's old snapshot, not lines added while paying.
	line = frappe.qb.DocType("Commera Cart Line")
	lines = (
		frappe.qb.from_(line)
		# //// Neoffice — the line's stock source (warehouse) too, to match the ordered one below
		.select(line.name, line.item_code, line.qty, line.attributes, line.warehouse)
		.where((line.parent == cart_name) & (line.parenttype == "Commera Cart") & (line.selected == 1))
		.orderby(line.idx)
		.for_update()
		.run(as_dict=True)
	)
	if not ordered_items:
		ordered_items = [frappe._dict(item_code=row.item_code, qty=row.qty) for row in lines]
	remaining = {row.name: cint(row.qty) for row in lines}
	for item in ordered_items:
		qty = cint(item.get("qty"))
		attributes = parse_attributes(item.get("custom_line_attributes"))
		candidates = sorted(
			(row for row in lines if row.item_code == item.get("item_code")),
			# //// Neoffice — after the attributes, the source that was ordered
			key=lambda row: (
				parse_attributes(row.attributes) != attributes,
				(row.warehouse or None) != item.get("warehouse"),
			),
		)
		for row in candidates:
			taken = min(qty, remaining[row.name])
			remaining[row.name] -= taken
			qty -= taken
			if not qty:
				break
	for row in lines:
		if remaining[row.name] <= 0:
			frappe.db.delete("Commera Cart Line", {"name": row.name})
		elif remaining[row.name] != cint(row.qty):
			frappe.db.set_value(
				"Commera Cart Line", row.name, "qty", remaining[row.name], update_modified=False
			)


def delete_abandoned_guest_carts():
	cutoff = add_days(now_datetime(), -ABANDONED_GUEST_CART_DAYS)
	names = frappe.get_all(
		"Commera Cart", filters={"user": ["is", "not set"], "modified": ["<", cutoff]}, pluck="name"
	)
	for batch in create_batch(names, 500):
		frappe.db.delete("Commera Cart Line", {"parent": ["in", batch], "parenttype": "Commera Cart"})
		frappe.db.delete("Commera Cart", {"name": ["in", batch]})
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # a daily job; each batch stands alone


def keep_guest_cart(login_manager=None):
	adopt_guest_cart(get_guest_cart_key())


def set_guest_cart_key(cart_key: str, new_cart_key: str):
	frappe.db.set_value(
		"Quotation",
		{"custom_guest_cart_key": cart_key, "order_type": "Shopping Cart", "docstatus": 0},
		"custom_guest_cart_key",
		new_cart_key,
		update_modified=False,
	)
	frappe.db.set_value(
		"Commera Cart", {"cart_key": cart_key}, "cart_key", new_cart_key, update_modified=False
	)


def adopt_guest_cart(cart_key: str | None, *, raise_on_deadlock: bool = False):
	"""Move a guest cart into the signed-in shopper's cart. Sign-in logs errors instead of raising."""
	guest_cart_name = cart_key and frappe.db.get_value("Commera Cart", {"cart_key": cart_key}, "name")
	if not guest_cart_name or is_guest():
		return
	frappe.db.savepoint("keep_guest_cart")
	try:
		with latest_committed_reads():
			try:
				guest_cart = frappe.get_doc("Commera Cart", guest_cart_name, for_update=True)
			except frappe.DoesNotExistError:
				guest_cart = None
			# Revalidate ownership after locking: another shopper may have adopted the token first.
			if guest_cart and not guest_cart.user and guest_cart.cart_key == cart_key:
				# //// Neoffice — into the cart of the same shop: a sign-in has not read the domain yet.
				account_cart = get_session_cart(shop_name=guest_cart.shop or "")
				if account_cart:
					merge_carts(guest_cart, account_cart)
				else:
					guest_cart.update({"user": frappe.session.user, "cart_key": None})
					guest_cart.save(ignore_permissions=True)
	except Exception as error:
		if raise_on_deadlock and isinstance(error, frappe.QueryDeadlockError):
			raise
		frappe.db.rollback(save_point="keep_guest_cart")
		frappe.db.release_savepoint("keep_guest_cart")
		frappe.log_error(title=f"Could not keep the guest cart {guest_cart_name} on sign-in")
	else:
		frappe.db.release_savepoint("keep_guest_cart")
	clear_guest_cart_cookie()


def merge_carts(guest_cart: CommeraCart, account_cart: CommeraCart):
	account_cart.add_lines(
		[
			{
				"item_code": row.item_code,
				"qty": row.qty,
				"attributes": parse_attributes(row.attributes),
				"selected": row.selected,
				# //// Neoffice — kept while still sold from there, chosen again otherwise
				"warehouse": sources.keep_if_listed(row.item_code, row.get("warehouse")),
			}
			for row in guest_cart.lines
		]
	)
	account_cart.cap_at_limits()
	account_cart.cap_at_stock()
	account_cart.set_attributes(parse_attributes(guest_cart.attributes))
	for code in get_discount_codes(guest_cart):
		try:
			account_cart.add_discount_code(code)
		except frappe.ValidationError:
			# A code the account cart refuses, such as one already used, is left behind.
			frappe.clear_last_message()
	from commera.gift_cards.redemption import get_cart_gift_card_ids, get_max_cards_per_order

	merged_cards = list(
		dict.fromkeys([*get_cart_gift_card_ids(account_cart), *get_cart_gift_card_ids(guest_cart)])
	)
	if merged_cards:
		account_cart.gift_cards = "\n".join(merged_cards[: get_max_cards_per_order()])
	account_cart.save(ignore_permissions=True)
	cart_records.join(guest_cart.name, account_cart.name)  # //// Neoffice — one shopper, one cart
	frappe.delete_doc("Commera Cart", guest_cart.name, ignore_permissions=True, force=True)
