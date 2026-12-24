# //// Neoffice — added file (no upstream equivalent). The cards of another system, brought over from a spreadsheet.
"""The file is read, checked and shown before anything is made: `check_file` writes nothing. A line with a mistake is
left out and handed back. Nobody is written to, and how the cards were sold (with VAT or not) is asked, never guessed."""

import csv
import re
import unicodedata
import zipfile
from datetime import date, datetime, timedelta

import erpnext
import frappe
from frappe import _
from frappe.database.database import savepoint
from frappe.utils.data import add_days, cint, cstr, flt, getdate, now_datetime, today
from frappe.utils.xlsxutils import read_xlsx_file_from_attached_file
from openpyxl.utils.exceptions import InvalidFileException

from commera.amount_limit import AMOUNT_LIMIT
from commera.commera_loyalty import ledger
from commera.commera_loyalty.cards import IMPORTED, SOURCE, find_customers, make_card
from commera.commera_loyalty.orders import ORIGIN, SALE_ACCOUNT, SOLD_WITHOUT_VAT
from commera.commera_loyalty.points import get_cart_company
from commera.commera_loyalty.sales import SOLD_WITH_VAT

ROWS_AT_MOST, AT_A_TIME = 2000, 200
CODE_LENGTHS = (4, 100)
SAMPLES = 3
EXACT_DIGITS = 15  # a spreadsheet keeps no more of a number: a longer code has lost its end
NOT_A_WORKBOOK = (zipfile.BadZipFile, InvalidFileException, KeyError)
# The words of a header, whatever the language of the file: whole first, then as a part of a longer one.
COLUMNS = {
	"code": ("code", "card number", "numero", "numéro", "nummer", "codice", "kartennummer", "gutscheincode"),
	"amount": (
		"balance",
		"solde",
		"saldo",
		"montant",
		"betrag",
		"importo",
		"amount",
		"value",
		"valeur",
		"wert",
		*("reste", "restant", "remaining", "residuo", "rimanente"),
	),
	"valid_upto": (
		*(
			"valid until",
			"valable jusquau",
			"gültig bis",
			"valido fino al",
			"expiry",
			"expiration",
			"échéance",
		),
		*(
			"ablauf",
			"scadenza",
			"end date",
			"date de fin",
			"fin de validité",
			"validité",
			"validity",
			"expire",
		),
	),
	"email": ("email", "e mail", "mail", "client email", "courriel", "customer"),
}
NEEDED = ("code", "amount")
WITH_VAT, WITHOUT_VAT = "with", "without"
ALSO_WRITTEN = {"CHF": ("fr", "sfr")}  # how a currency is written beside its code and its symbol
SENT_FOR = "gift_card_import"  # what CardFileStep.vue writes on the file it sends


def check_file(file_url: str, columns: dict | None = None) -> dict:
	"""What the file holds, line by line, with what is wrong; nothing is written. `unsure`: what two columns could be
	(a first and a remaining balance), for the merchant to say which one."""
	headers, lines = read_file(file_url)
	places, unsure = (read_places(columns, headers), []) if columns else find_columns(headers)
	rows = check_rows(lines, places)
	find_owners(rows)
	ready = [row for row in rows if not row["error"]]
	return {
		"headers": headers,
		"samples": [
			[cstr(cells[place]) if place < len(cells) else "" for place in range(len(headers))]
			for _number, cells in lines[:SAMPLES]
		],
		"columns": places,
		"unsure": unsure,
		"missing": [field for field in NEEDED if field not in places],
		"rows": rows,
		"total": len(rows),
		"ready": len(ready),
		"amount": flt(sum(row["amount"] for row in ready if not row["expired"]), 2),
	}


def import_file(
	file_url: str,
	sold: str,
	*,
	columns: dict | None,
	account: str | None,
	default_end: str | None,
	company: str,
	start=0,
):
	"""Makes the cards of the ready lines, a few hundred at a time: `next` says where the following call starts, `left`
	the lines whose code was taken in the meantime."""
	values = {SOURCE: IMPORTED, **get_origin_values(sold, account, company)}
	headers, lines = read_file(file_url)
	places = read_places(columns, headers) if columns else find_columns(headers)[0]
	if not set(NEEDED) <= set(places):
		frappe.throw(_("Say which column holds the code and which one holds the balance."))
	default_end = check_default_end(default_end)
	rows = check_rows(lines, places)[cint(start) : cint(start) + AT_A_TIME]
	find_owners(rows)
	left, made = [], 0
	for row in rows:
		if row["error"]:
			continue
		name = None
		with savepoint(catch=frappe.UniqueValidationError):
			end = row["valid_upto"] or default_end
			name = make_card(row["amount"], row["customer"], code=row["code"], valid_upto=end, **values)
			text = _("Imported: {0}.").format(ledger.money(row["amount"]))
			ledger.note(name, "imported", text, kind="imported", change=row["amount"], left=row["amount"])
			made += 1
		if not name:
			frappe.clear_last_message()
			left.append({**row, "error": _("This code already exists")})
	following = cint(start) + AT_A_TIME
	if following >= len(lines):
		following = None
		forget_file(file_url)
	return {"made": made, "left": left, "next": following}


def read_places(columns: dict, headers: list[str]) -> dict[str, int]:
	"""The columns the merchant chose, one for each thing; none for what his file does not hold."""
	chosen = {field: cint(columns[field]) for field in COLUMNS if columns.get(field) not in (None, "")}
	places = list(chosen.values())
	if len(set(places)) < len(places) or not all(0 <= place < len(headers) for place in places):
		frappe.throw(_("Choose a different column for each thing."))
	return chosen


def forget_file(file_url: str):
	"""A list of codes does not stay on the server once they are made. Only the file sent here for it goes."""
	sent = {"file_url": file_url, "owner": frappe.session.user, "is_private": 1}
	delete_files(sent)


def forget_old_files():
	"""Every night: a page reloaded in the middle of an import says nothing to the server, and its codes would stay."""
	delete_files(
		{"attached_to_field": SENT_FOR, "is_private": 1, "creation": ["<", add_days(now_datetime(), -1)]}
	)


def delete_files(sent: dict):
	for name in frappe.get_all("File", {**sent, "attached_to_name": ["is", "not set"]}, pluck="name"):
		frappe.delete_doc("File", name, ignore_permissions=True)


def check_default_end(day: str | None) -> str | None:
	if not day:
		return None
	if getdate(day) < getdate(today()):
		frappe.throw(_("The date for the cards without one is today or later."))
	return cstr(getdate(day))


def get_origin_values(sold: str, account: str | None, company: str) -> dict:
	"""How these cards were sold decides how they pay (orders.py): a VAT already paid is not counted again, one that
	was never paid is counted when the card is used, on the account that holds what the shop owes."""
	if sold not in (WITH_VAT, WITHOUT_VAT):
		frappe.throw(_("Say whether these cards were sold with VAT or without."))
	kept = all(frappe.get_meta("Coupon Code").has_field(field) for field in (ORIGIN, SALE_ACCOUNT))
	if sold == WITH_VAT:
		return {ORIGIN: SOLD_WITH_VAT} if kept else {}
	if not kept:
		frappe.throw(
			_("Cards sold without VAT need the till's application, which keeps the account they sit on.")
		)
	if account not in {row["name"] for row in get_card_accounts(company)}:
		frappe.throw(_("Choose the account that holds the cards sold without VAT."))
	return {ORIGIN: SOLD_WITHOUT_VAT, SALE_ACCOUNT: account}


def get_card_accounts(company: str) -> list[dict]:
	"""The accounts such cards can sit on: a debt of the company. The one its cards use already comes first."""
	usable = {"company": company, "is_group": 0, "disabled": 0, "freeze_account": ["!=", "Yes"]}
	fields = ["name", "account_name", "account_number"]
	accounts = frappe.get_all(
		"Account", {**usable, "root_type": "Liability", "account_type": ["in", ["", "Temporary"]]}, fields
	)
	used = []
	if frappe.get_meta("Coupon Code").has_field(SALE_ACCOUNT):
		used = frappe.get_all("Coupon Code", {SALE_ACCOUNT: ["is", "set"]}, pluck=SALE_ACCOUNT, distinct=True)
	if used:
		known = {account.name for account in accounts}
		accounts += [
			row
			for row in frappe.get_all("Account", {**usable, "name": ["in", used]}, fields)
			if row.name not in known
		]
	return sorted(accounts, key=lambda row: (row.name not in used, row.account_number or "", row.name))


# The file


def read_file(file_url: str) -> tuple[list[str], list[list]]:
	"""(headers, lines), each line with its number in the file."""
	file = frappe.get_doc("File", {"file_url": file_url})
	file.check_permission("read")
	if not file.is_private:
		frappe.throw(_("This file holds codes, and anybody can open it. Send it as a private file."))
	grid = read_grid(file)
	if grid is None:
		frappe.throw(
			_("This file is not a readable Excel or CSV file. Save it again from Excel, or export it as CSV.")
		)
	filled = [(number, row) for number, row in enumerate(grid, 1) if any(cstr(cell).strip() for cell in row)]
	if len(filled) < 2:
		frappe.throw(_("The file is empty. It needs a line of titles, then one line for each card."))
	if len(filled) - 1 > ROWS_AT_MOST:
		frappe.throw(_("The file has more than {0} cards. Split it.").format(ROWS_AT_MOST))
	return [cstr(cell).strip() for cell in filled[0][1]], filled[1:]


def read_grid(file) -> list | None:
	content = file.get_content()
	if cstr(file.file_name).lower().endswith((".csv", ".txt")):
		if isinstance(content, bytes):  # Excel writes a CSV in the alphabet of the computer
			content = content.decode("cp1252", errors="replace")
		return read_csv(content.lstrip("\ufeff"))
	if not isinstance(content, bytes) or not content:
		return None
	try:
		return read_xlsx_file_from_attached_file(fcontent=content)
	except NOT_A_WORKBOOK:
		return None


def read_csv(text: str) -> list[list[str]]:
	titles = text.split("\n", 1)[0]
	separator = max(";\t,", key=titles.count)
	return list(csv.reader(text.splitlines(), delimiter=separator))


def normalize_header(text) -> str:
	return "".join(sign for sign in cstr(text).strip().casefold() if sign.isalnum() or sign == " ").strip()


def find_columns(headers: list[str]) -> tuple[dict[str, int], list[str]]:
	"""(the column of each thing, the things two columns could be). A column with the very name of a thing wins, but for
	the balance: beside « Balance », « Remaining balance » is the one that counts."""
	words = [(field, normalize_header(word)) for field, known in COLUMNS.items() for word in known]
	whole, part = {field: [] for field in COLUMNS}, {field: [] for field in COLUMNS}
	for place, name in enumerate(map(normalize_header, headers)):
		if named := next((field for field, word in words if name == word), None):
			whole[named].append(place)
		elif named := next((field for field, word in words if word in name), None):
			part[named].append(place)
	fitting = {
		field: whole[field] + part[field] if field == "amount" else whole[field] or part[field]
		for field in COLUMNS
	}
	places = {field: places[0] for field, places in fitting.items() if len(places) == 1}
	return places, [field for field, places in fitting.items() if len(places) > 1]


# The lines


def check_rows(lines: list, places: dict[str, int]) -> list[dict]:
	units = get_units(erpnext.get_company_currency(get_cart_company()))
	read = [read_row(number, cells, places, units) for number, cells in lines]
	known, first = get_known_codes([row["code"] for row in read]), {}
	for row in read:
		code = fold(row["code"])
		if not row["error"] and code in known:
			row["error"] = _("This code already exists")
		if code in first:
			row["error"] = row["error"] or _("Same code as line {0}").format(first[code])
		elif code:
			first[code] = row["row"]
	return read


def find_owners(rows: list[dict]):
	customers = find_customers({row["email"] for row in rows if row["email"]})
	for row in rows:
		row["customer"] = customers.get(row["email"])


def get_units(currency: str) -> set[str]:
	"""What may stand beside an amount: the shop's own currency. Fifty euros are not fifty francs."""
	symbol = frappe.db.get_value("Currency", currency, "symbol", cache=True)
	return {unit.casefold().strip(". ") for unit in (currency, symbol or "", *ALSO_WRITTEN.get(currency, ()))}


def read_row(number: int, cells: list, places: dict[str, int], units: set[str]) -> dict:
	def cell(field):
		place = places.get(field)
		return cells[place] if place is not None and place < len(cells) else None

	row = {
		"row": number,
		"code": read_code(cell("code")),
		"email": cstr(cell("email")).strip().lower(),
		"error": None,
	}
	row |= {"amount": 0.0, "valid_upto": None, "expired": False}
	shortest, longest = CODE_LENGTHS
	if not row["code"]:
		row["error"] = _("Code missing")
	elif is_cut(cell("code")):
		row["error"] = _("The spreadsheet cut this code: write the column as text")
	elif not shortest <= len(row["code"]) <= longest:
		row["error"] = _("A code has between {0} and {1} characters").format(shortest, longest)
	amount = read_amount(cell("amount"), units)
	if amount is None:
		written = cstr(cell("amount")).strip()
		unread = _("Amount not understood: {0}").format(written) if written else _("Amount missing")
		row["error"] = row["error"] or unread
	elif not 0 < amount < AMOUNT_LIMIT:
		row["error"] = row["error"] or _("Nothing is left on this card")
	row["amount"] = amount or 0.0
	try:
		end = read_date(cell("valid_upto"))
	except ValueError:
		end, row["error"] = None, row["error"] or _("Date not understood")
	row["valid_upto"], row["expired"] = cstr(end) if end else None, bool(end and end < getdate(today()))
	return row


def get_known_codes(codes: list[str]) -> set[str]:
	codes = [code for code in codes if code]
	if not codes:
		return set()
	return {
		fold(code)
		for code in frappe.get_all("Coupon Code", {"coupon_code": ["in", codes]}, pluck="coupon_code")
	}


def fold(code: str) -> str:
	"""As the database compares two codes: NOËL-01 and noel-01 are one."""
	signs = unicodedata.normalize("NFKD", code)
	return "".join(sign for sign in signs if not unicodedata.combining(sign)).casefold().strip()


def is_cut(cell) -> bool:
	"""6012345678901234 kept as a number ends with a 0, and a CSV says 6.01235E+15: neither is the code any more."""
	if isinstance(cell, int | float):
		return abs(cell) >= 10**EXACT_DIGITS
	return bool(re.fullmatch(r"\d([.,]\d+)?E\+?\d+", cstr(cell).strip(), re.I))


def read_code(cell) -> str:
	"""A spreadsheet keeps a code made of digits as a number."""
	if isinstance(cell, float) and cell.is_integer():
		cell = int(cell)
	return cstr(cell).strip()


def read_amount(cell, units: set[str] | tuple = ()) -> float | None:
	"""CHF 1'234.50, 1 234,50, 50.-: an amount as it is written here, None for what is not one. `units`: get_units."""
	if isinstance(cell, int | float):
		return flt(cell, 2)
	text = re.sub(r"[\s'`\u2019\u00a0\u202f]", "", cstr(cell))
	written = re.fullmatch(r"([^\d-]*)(-?\d[\d.,]*?)(?:[.,][-\u2013\u2014]+)?([^\d]*)", text)
	if not written:
		return None
	before, number, after = written.groups()
	if any(unit.casefold().strip(".") not in {"", *units} for unit in (before, after)):
		return None
	*whole, decimals = re.split(r"[.,]", number)
	if not whole:
		whole, decimals = [decimals], ""
	# "50.000" is fifty or fifty thousand: an amount that reads two ways is not read at all.
	if len(decimals) > 2 or any(len(part) != 3 for part in whole[1:]):
		return None
	return flt(f"{''.join(whole)}.{decimals or 0}", 2)


def read_date(cell) -> date | None:
	"""The day first, as it is written here. ValueError for what is no date."""
	if isinstance(cell, datetime):
		return cell.date()
	if isinstance(cell, date) or not cstr(cell).strip():
		return cell or None
	if isinstance(cell, int | float):  # the days a spreadsheet counts from 1900
		if not 20000 < cell < 100000:
			raise ValueError
		return date(1899, 12, 30) + timedelta(days=int(cell))
	text = cstr(cell).strip().split(" ")[0].split("T")[0]
	parts = re.split(r"[./-]", text)
	if len(parts) != 3 or not all(part.isdigit() for part in parts):
		raise ValueError
	year, month, day = parts if len(parts[0]) == 4 else reversed(parts)
	return date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day))
