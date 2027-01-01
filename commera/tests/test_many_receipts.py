# //// Neoffice — added file (no upstream equivalent)
"""The refunds of a year of receipts: one condition per receipt, chained one in the other, went past Python's recursion
limit, and the revenue over 12 months answered with an error."""

from functools import partial
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from frappe.utils.data import cstr, flt, now, nowdate
from pypika.terms import Criterion

from commera.api.admin.analytics import get_revenue_report
from commera.orders.payments import (
	read_refund_entries,
	refund_receipt_groups,
	refund_receipt_key,
)
from commera.orders.refunds import read_matching_receipts
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import STORE_ORDER_TYPE
from commera.tests.test_admin_fulfilment import record_queries
from commera.tests.test_admin_orders import COMPANY, acting_as, make_test_sales_order

A_YEAR = 5200
# As a buyer, a bank, or staff writes them. The last ones differ from the first by what MariaDB does not tell apart.
REFERENCES = [
	"ZZ-Réf 1",
	'ZZ-O\'Neil "card" \\ 50% _',
	"ZZ-Zürich 東京",
	"ZZ-ref 1",
	"ZZ-RÉF 1",
	"ZZ-Réf 1  ",
	" ZZ-Réf 1",
	"",
	None,
]


def chained_as_before(criteria):
	return Criterion.any(criteria)


class ManyReceiptsCase(IntegrationTestCase):  # role-check: ok rows of the books, nobody's act
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		self.customer = make_test_sales_order(order_type=STORE_ORDER_TYPE).customer

	def book(self, reference, kind="Receive", amount=100, **values):
		"""One row of the books, as a payment of any age left it: no reference is refused, however odd."""
		entry = frappe.new_doc("Payment Entry")
		entry.update(
			{
				"payment_type": kind,
				"party_type": "Customer",
				"party": self.customer,
				"company": COMPANY,
				"posting_date": nowdate(),
				"paid_amount": amount,
				"base_paid_amount": amount,
				"source_exchange_rate": 1,
				"docstatus": 1,
				**values,
			}
		)
		entry.name = f"ZZ-PAY-{frappe.generate_hash(length=12)}"
		entry.db_insert()
		# None stays NULL, as an entry with no reference has it
		frappe.db.set_value("Payment Entry", entry.name, "reference_no", reference, update_modified=False)
		return frappe._dict(entry.as_dict(), name=entry.name, reference_no=reference)

	def a_year_of(self, *receipts) -> list:
		"""These receipts among those of a year, each with a reference of its own."""
		others = [
			frappe._dict(
				name=f"ZZ-OTHER-{number}",
				reference_no=f"zz_session_{number:06}",
				party_type="Customer",
				party=f"ZZ Customer {number}",
				company=COMPANY,
			)
			for number in range(A_YEAR)
		]
		return [*others[: A_YEAR // 2], *receipts, *others[A_YEAR // 2 :]]


class TestAYearOfReceipts(ManyReceiptsCase):  # role-check: ok rows of the books, nobody's act
	def test_the_refund_of_one_is_found_among_all(self):
		receipt = self.book("ZZ-one-of-many")
		refund = self.book("ZZ-one-of-many", "Pay", 40)

		found = read_refund_entries(self.a_year_of(receipt))

		self.assertEqual({key: names(rows) for key, rows in found.items()}, {key_of(receipt): [refund.name]})
		self.assertEqual(flt(found[key_of(receipt)][0].group_base_paid), 100)

	def test_the_receipts_that_share_a_reference_are_found_among_all(self):
		first, second = self.book("ZZ-shared"), self.book("ZZ-shared")
		bare = self.book(None)

		found = read_matching_receipts(self.a_year_of(first, bare))

		self.assertEqual(
			{key: set(names(rows)) for key, rows in found.items()},
			{key_of(first): {first.name, second.name}, key_of(bare): {bare.name}},
		)

	def test_the_revenue_of_twelve_months_counts_what_went_back(self):
		order = make_test_sales_order(order_type=STORE_ORDER_TYPE)
		self.customer = order.customer
		receipts = [f"ZZ-YEAR-{frappe.generate_hash(length=8)}-{number}" for number in range(A_YEAR)]
		self.receive(order, receipts)
		merchant = create_user("zz-year-merchant@example.com", COMMERA_ADMIN).name
		with acting_as(merchant):
			before = get_revenue_report(months=12)["stats"]["refunds"]["value"]
		self.book(receipts[7], "Pay", 0.01, base_paid_amount=0.01)

		with acting_as(merchant):
			after = get_revenue_report(months=12)["stats"]["refunds"]["value"]

		self.assertAlmostEqual(after - before, 0.01, places=4)

	def receive(self, order, references):
		"""The order's total in as many receipts, written at once."""
		share = flt(order.base_grand_total) / len(references)
		common = {"owner": "Administrator", "creation": now(), "modified": now(), "docstatus": 1}
		entry = {
			**common,
			"payment_type": "Receive",
			"party_type": "Customer",
			"party": order.customer,
			"company": COMPANY,
			"posting_date": nowdate(),
			"source_exchange_rate": 1,
			"paid_from_account_currency": order.currency,
		}
		line = {
			**common,
			"parenttype": "Payment Entry",
			"parentfield": "references",
			"reference_doctype": "Sales Order",
			"reference_name": order.name,
		}
		entries = [(name, name, share, share, *entry.values()) for name in references]
		lines = [(f"{name}-L", name, share, *line.values()) for name in references]
		fields = ["name", "reference_no", "paid_amount", "base_paid_amount", *entry]
		frappe.db.bulk_insert("Payment Entry", fields, entries)
		frappe.db.bulk_insert("Payment Entry Reference", ["name", "parent", "allocated_amount", *line], lines)


def names(rows) -> list:
	return [row.name for row in rows]


def key_of(entry) -> tuple:
	return refund_receipt_key(entry)


class TestTheSameAnswerAsBefore(ManyReceiptsCase):  # role-check: ok rows of the books, nobody's act
	"""The conditions are the same, in the same order: only how they hang together changed."""

	def as_before(self, action):
		with patch("commera.orders.neo_payments.any_of", chained_as_before):
			return action()

	def test_the_question_is_the_same_to_the_letter(self):
		receipts = [self.book(reference) for reference in REFERENCES]
		entry = frappe.qb.DocType("Payment Entry")
		for count in range(1, len(receipts) + 1):
			with self.subTest(count):
				ask = partial(refund_receipt_groups, entry, receipts[:count])
				self.assertEqual(ask().get_sql(), self.as_before(ask).get_sql())

	def test_the_same_rows_are_locked_and_no_other(self):
		receipts = [self.book(reference) for reference in REFERENCES]
		for reference in REFERENCES:
			self.book(reference, "Pay", 10)
		for read in (read_refund_entries, read_matching_receipts):
			with self.subTest(read.__name__):
				ask = partial(record_queries, partial(read, receipts, for_update=True))
				asked = ask()
				self.assertEqual(asked, self.as_before(ask))
				self.assertTrue([query for query in asked if "for update" in query])

	def test_a_reference_finds_the_same_payments_however_it_is_written(self):
		receipts = [self.book(reference) for reference in REFERENCES]
		refunds = [self.book(reference, "Pay", 10) for reference in REFERENCES]
		other = self.book("ZZ-Réf 1", "Pay", 10, company="ZZ Another Company")
		others = [self.book("ZZ-Réf 1", "Pay", 10, party="ZZ Another"), other]

		for receipt in [*receipts, None]:
			with self.subTest(receipt and receipt.reference_no):
				asked = receipts if receipt is None else [receipt]
				for read in (read_refund_entries, read_matching_receipts):
					self.assertEqual(read(asked), self.as_before(partial(read, asked)))

		found = {name for rows in read_refund_entries(receipts).values() for name in names(rows)}
		self.assertEqual(found, {refund.name for refund in refunds if refund.reference_no is not None})
		self.assertFalse(found & set(names(others)))

	def test_no_refund_is_counted_twice(self):
		"""MariaDB reads « Réf 1 », « ref 1 », and « RÉF 1 » as one reference: each refund still comes back once."""
		receipts = [self.book(reference) for reference in REFERENCES]
		for reference in REFERENCES:
			self.book(reference, "Pay", 10)

		found = [name for rows in read_refund_entries(receipts).values() for name in names(rows)]

		self.assertEqual(len(found), len(set(found)))
		self.assertEqual(
			{cstr(key[0]) for key in read_refund_entries(receipts)}, {cstr(r) for r in REFERENCES}
		)
