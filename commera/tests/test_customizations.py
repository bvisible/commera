import re  # //// Neoffice — read by the test of the labels, below

import frappe
from frappe.tests import IntegrationTestCase

from commera.commera_ecommerce import customizations as ecommerce  # //// Neoffice
from commera.customizations import (
	MODULES,
	create_customizations,
	delete_customizations,
	get_fields_by_doctype,
)
from commera.webshop_catalog.item_fields import ITEM, leave_item_alone  # //// Neoffice


def get_present_fields() -> set[tuple[str, str]]:
	return {
		(doctype, field["fieldname"])
		for module in MODULES
		for doctype, fields in get_fields_by_doctype(module.CUSTOM_FIELDS).items()
		for field in fields
		if frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": field["fieldname"]})
		and doctype != ITEM  # //// Neoffice — none of ours is there: one that is belongs to another app
	}


def get_present_setters() -> list[dict]:
	return [
		setter
		for module in MODULES
		for setter in module.PROPERTY_SETTERS
		if frappe.db.get_value(
			"Property Setter",
			{
				"doc_type": setter["doctype"],
				"field_name": setter["fieldname"],
				"property": setter["property"],
			},
			"value",
		)
		== setter["value"]
	]


def has_payment_request_link() -> bool:
	return bool(
		frappe.db.exists("DocType Link", {"parent": "Sales Order", "link_doctype": "Gateway Payment Request"})
	)


class TestCustomizations(IntegrationTestCase):
	def test_setup_creates_every_field_and_setter_and_is_repeatable(self):
		create_customizations()
		create_customizations()

		self.assertEqual(
			get_present_fields(),
			{
				(doctype, field["fieldname"])
				for m in MODULES
				# //// Neoffice — what is declared for the Item never reaches a site
				for doctype, fields in get_fields_by_doctype(leave_item_alone(m.CUSTOM_FIELDS)).items()
				for field in fields
			},
		)
		self.assertEqual(len(get_present_setters()), sum(len(m.PROPERTY_SETTERS) for m in MODULES))
		self.assertTrue(frappe.get_meta("Shipment").get_field("custom_sales_order"))
		self.assertTrue(has_payment_request_link())

	def test_uninstall_removes_every_field_and_setter(self):
		self.addCleanup(frappe.db.commit)
		self.addCleanup(create_customizations)

		delete_customizations()

		self.assertEqual(get_present_fields(), set())
		self.assertEqual(get_present_setters(), [])
		self.assertFalse(frappe.get_meta("Shipment").get_field("custom_sales_order"))
		self.assertFalse(has_payment_request_link())


# //// Neoffice — added test: a Data field is a varchar and counts whole against MariaDB's row limit; Sales Invoice has no room left.
class TestBillingFieldsStayTextColumns(IntegrationTestCase):
	def test_the_business_billing_fields_are_text_columns_on_every_document(self):
		by_doctype = get_fields_by_doctype(ecommerce.CUSTOM_FIELDS)
		for doctype in ("Quotation", "Sales Order", "Sales Invoice"):
			fields = {field["fieldname"]: field["fieldtype"] for field in by_doctype[doctype]}
			self.assertEqual(fields["commera_billing_name"], "Small Text", doctype)
			self.assertEqual(fields["commera_billing_tax_id"], "Small Text", doctype)

	def test_the_sales_invoice_keeps_room_for_the_billing_fields(self):
		"""The failure was on a site, not in the declaration: the table must take both columns."""
		for fieldname in ("commera_billing_name", "commera_billing_tax_id"):
			if not frappe.db.has_column("Sales Invoice", fieldname):
				continue
			data_type = frappe.db.sql(
				"select data_type from information_schema.columns "
				"where table_schema = database() and table_name = 'tabSales Invoice' and column_name = %s",
				fieldname,
			)[0][0]
			self.assertIn(data_type, ("text", "tinytext", "mediumtext", "longtext"), fieldname)


# //// Neoffice — added test (31.12.2026): « DisplayName » stood on the ERP's form of an item group, where no one could translate it.
class TestAFieldIsNamedInWords(IntegrationTestCase):
	def test_no_visible_field_is_labelled_with_its_code_name(self):
		glued = [
			(doctype, field["fieldname"], field["label"])
			for module in MODULES
			for doctype, fields in get_fields_by_doctype(module.CUSTOM_FIELDS).items()
			for field in fields
			if not field.get("hidden") and re.search(r"[a-z][A-Z]|_", field.get("label") or "")
		]
		self.assertEqual(glued, [])
