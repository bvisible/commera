# Copyright (c) 2026, company@bwhstudios.com and Contributors
# See license.txt

"""The dashboard Locations API: switching store pickup on and giving each warehouse its pickup address."""

from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user  # //// Neoffice
from frappe.permissions import add_user_permission  # //// Neoffice
from frappe.tests import IntegrationTestCase

from commera.api.admin.settings import (
	find_address_location,
	get_locations,
	save_pickup_address,
	save_store_pickup,
	save_warehouse_pickup,
)
from commera.localization.street import HOUSE_NUMBER_FIELD  # //// Neoffice
from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER  # //// Neoffice
from commera.tests.test_swiss_address import ensure_house_number_field  # //// Neoffice

# //// Neoffice — who runs the shop, and who only sells
SHOP_OWNER = "pickup-places-owner@example.com"
# User Permissions outlive the test that gives them: this admin is another one.
KEPT_OUT = "pickup-places-kept-out@example.com"
SELLER = "pickup-places-seller@example.com"
SHOP_USER = "pickup-places-user@example.com"

PIN_GEOJSON = frappe.as_json(
	{
		"type": "FeatureCollection",
		"features": [
			{
				"type": "Feature",
				"properties": {},
				"geometry": {"type": "Point", "coordinates": [46.6753, 24.7136]},
			}
		],
	}
)


def find_warehouse(screen, name):
	return next((warehouse for warehouse in screen["warehouses"] if warehouse["name"] == name), None)


class TestAdminLocations(IntegrationTestCase):
	# //// Neoffice — before any test: adding a field commits what was made until then
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_house_number_field()

	def setUp(self):
		self.company = frappe.db.get_value(
			"Warehouse", frappe.get_cached_value("Commera Settings", None, "ecommerce_warehouse"), "company"
		)
		# A rolled-back Single stays in Redis and would leak the switch into later tests.
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")

	def create_warehouse(self, **values) -> str:
		warehouse = frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": f"ZZ Location {frappe.generate_hash(length=6)}",
				"company": self.company,
				**values,
			}
		)
		return warehouse.insert(ignore_permissions=True).name

	# //// Neoffice — the shop's admin holds no right to write a Warehouse or an Address: its pickup places are its own to set
	def test_the_shops_admin_sets_its_pickup_places_and_nothing_else_of_the_erp(self):
		create_user(SHOP_OWNER, COMMERA_ADMIN)
		warehouse = self.create_warehouse()
		save_pickup_address(
			warehouse, self.address_values()
		)  # by somebody else: its owner could write it anyway
		with self.set_user(SHOP_OWNER):
			self.assertFalse(frappe.has_permission("Warehouse", "write"))
			save_warehouse_pickup(warehouse, 1)
			choices = {"delay": 120, "instructions": "Ring."}
			screen = save_pickup_address(warehouse, self.address_values(city="Jeddah"), choices)
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("Warehouse", warehouse).save()
		place = find_warehouse(screen, warehouse)
		self.assertTrue(place["allow_pickup"])
		self.assertEqual(
			(place["address"]["city"], place["pickup"]["delay"], place["pickup"]["instructions"]),
			("Jeddah", 120, "Ring."),
		)
		self.assertEqual(self.count_addresses(warehouse), 1)

	# //// Neoffice — the address of a place may be the company's too
	def test_the_shops_admin_does_not_rewrite_the_companys_address(self):
		create_user(SHOP_OWNER, COMMERA_ADMIN)
		warehouse = self.create_warehouse()
		shared, doc = self.share_address(warehouse)

		with self.set_user(SHOP_OWNER):
			screen = save_pickup_address(warehouse, self.address_values(city="Jeddah"))
		place = find_warehouse(screen, warehouse)["address"]
		self.assertEqual(place["city"], "Jeddah")
		self.assertNotEqual(place["name"], shared["name"])
		doc.reload()
		self.assertEqual((doc.city, [link.link_doctype for link in doc.links]), ("Riyadh", ["Company"]))

		# The company's own changes do not come back on the place.
		doc.city = "Dammam"
		doc.save()
		self.assertEqual(find_warehouse(get_locations(), warehouse)["address"]["city"], "Jeddah")

		# Who may write the company's address goes on writing it.
		other = self.create_warehouse()
		doc.append("links", {"link_doctype": "Warehouse", "link_name": other})
		doc.save()
		save_pickup_address(other, self.address_values(city="Abha"))
		self.assertEqual(frappe.db.get_value("Address", doc.name, "city"), "Abha")

	# //// Neoffice — the form sends the address with the hours, whether somebody touched it or not
	def test_the_hours_alone_leave_the_companys_address_to_the_place(self):
		create_user(SHOP_OWNER, COMMERA_ADMIN)
		warehouse = self.create_warehouse()
		swiss = {"country": "Switzerland", "pincode": "1003", "city": "Lausanne"}
		_shared, doc = self.share_address(warehouse, custom_store_location=PIN_GEOJSON, **swiss)
		frappe.db.set_value("Address", doc.name, {"address_line1": "Pickup Street", HOUSE_NUMBER_FIELD: "10"})
		shown = find_warehouse(get_locations(), warehouse)["address"]
		self.assertEqual(shown["address_line1"], "Pickup Street 10")

		with self.set_user(SHOP_OWNER):
			place = find_warehouse(save_pickup_address(warehouse, shown, {"delay": 240}), warehouse)
		self.assertEqual((place["address"]["name"], place["pickup"]["delay"]), (doc.name, 240))
		self.assertEqual(self.count_addresses(warehouse), 1)

		# An address of its own has the number of the first one, and loses it when its line does.
		with self.set_user(SHOP_OWNER):
			moved = find_warehouse(save_pickup_address(warehouse, {**shown, "city": "Morges"}), warehouse)
			self.assertNotEqual(moved["address"]["name"], doc.name)
			self.assertEqual(moved["address"]["address_line1"], "Pickup Street 10")
			frappe.db.set_value("Address", moved["address"]["name"], HOUSE_NUMBER_FIELD, "10")
			values = {**moved["address"], "address_line1": "Pickup Street"}
			moved = find_warehouse(save_pickup_address(warehouse, values), warehouse)
		self.assertEqual(moved["address"]["address_line1"], "Pickup Street")

	# //// Neoffice — such a pin draws no map, and the hours are saved all the same
	def test_a_pin_that_cannot_be_read_keeps_no_hours_from_being_saved(self):
		warehouse = self.create_warehouse()
		shown = find_warehouse(save_pickup_address(warehouse, self.address_values()), warehouse)["address"]
		frappe.db.set_value("Address", shown["name"], "custom_store_location", "{half a pin")
		values = {**shown, "custom_store_location": "{half a pin"}
		place = find_warehouse(save_pickup_address(warehouse, values, {"delay": 240}), warehouse)
		self.assertEqual(place["pickup"]["delay"], 240)

	# //// Neoffice — User Permissions hold on the address as on the warehouse
	def test_an_address_kept_from_the_shops_admin_stays_as_it_is(self):
		create_user(KEPT_OUT, COMMERA_ADMIN)
		own, shared = self.create_warehouse(), self.create_warehouse()
		mine = find_warehouse(save_pickup_address(own, self.address_values()), own)["address"]["name"]
		_shown, companys = self.share_address(shared)
		_shown, allowed = self.share_address(self.create_warehouse())
		add_user_permission("Address", allowed.name, KEPT_OUT)
		for warehouse, name in ((own, mine), (shared, companys.name)):
			with self.subTest(name), self.set_user(KEPT_OUT), self.assertRaises(frappe.PermissionError):
				save_pickup_address(warehouse, self.address_values(city="Jeddah"))
			self.assertEqual(frappe.db.get_value("Address", name, "city"), "Riyadh")
			self.assertEqual(self.count_addresses(warehouse), 1)
		# Somebody who may write it shares it with him: it is theirs to give.
		frappe.share.add("Address", companys.name, KEPT_OUT, write=1)
		with self.set_user(KEPT_OUT):
			save_pickup_address(shared, self.address_values(city="Jeddah"))
		self.assertEqual(frappe.db.get_value("Address", companys.name, "city"), "Jeddah")
		# Nor does he make one: it would be out of his sight too.
		bare = self.create_warehouse()
		with self.set_user(KEPT_OUT), self.assertRaises(frappe.PermissionError):
			save_pickup_address(bare, self.address_values())

	# //// Neoffice — reading a warehouse is not running the shop, and running the shop does not open every warehouse
	def test_who_may_not_set_a_pickup_place(self):
		create_user(SELLER, "Sales User")
		create_user(SHOP_USER, COMMERA_USER)
		create_user(KEPT_OUT, COMMERA_ADMIN)
		warehouse, allowed = self.create_warehouse(), self.create_warehouse()
		add_user_permission("Warehouse", allowed, KEPT_OUT)
		with self.set_user(SELLER):
			self.assertTrue(frappe.has_permission("Warehouse", "read", warehouse))
		for user in (SELLER, SHOP_USER, KEPT_OUT, "Guest"):
			for save in (
				lambda: save_warehouse_pickup(warehouse, 1),
				lambda: save_pickup_address(warehouse, self.address_values(), {"delay": 120}),
			):
				with self.subTest(user=user), self.set_user(user), self.assertRaises(frappe.PermissionError):
					save()
				self.assertEqual(
					frappe.db.get_value(
						"Warehouse", warehouse, ["custom_store_pickup", "commera_pickup_delay"]
					),
					(0, 0),
				)
				self.assertEqual(self.count_addresses(warehouse), 0)

	def share_address(self, warehouse: str, **values) -> tuple[dict, object]:
		"""The address of the place is the company's too: as the settings show it, and its record."""
		screen = save_pickup_address(warehouse, self.address_values(**values))
		shown = find_warehouse(screen, warehouse)["address"]
		doc = frappe.get_doc("Address", shown["name"])
		doc.append("links", {"link_doctype": "Company", "link_name": self.company})
		doc.save()
		return shown, doc

	def count_addresses(self, warehouse: str) -> int:
		return frappe.db.count("Dynamic Link", {"parenttype": "Address", "link_name": warehouse})

	def address_values(self, **values) -> dict:
		return {
			"address_line1": "1 Pickup Street",
			"city": "Riyadh",
			"country": frappe.get_cached_value("Company", self.company, "country"),
			**values,
		}

	def test_lists_active_warehouses_only(self):
		active = self.create_warehouse()
		disabled = self.create_warehouse(disabled=1)

		screen = get_locations()

		self.assertIsNotNone(find_warehouse(screen, active))
		self.assertIsNone(find_warehouse(screen, disabled))

	def test_store_pickup_switch_is_saved(self):
		self.assertEqual(save_store_pickup(1)["store_pickup_enabled"], 1)
		self.assertEqual(save_store_pickup(0)["store_pickup_enabled"], 0)

	def test_warehouse_pickup_switch_is_saved(self):
		warehouse = self.create_warehouse()

		screen = save_warehouse_pickup(warehouse, 1)

		self.assertEqual(find_warehouse(screen, warehouse)["allow_pickup"], 1)
		self.assertEqual(frappe.db.get_value("Warehouse", warehouse, "custom_store_pickup"), 1)

	def test_pickup_address_is_a_shop_address_linked_to_the_warehouse(self):
		warehouse = self.create_warehouse(custom_store_pickup=1)

		screen = save_pickup_address(warehouse, self.address_values(custom_store_location=PIN_GEOJSON))

		address = frappe.get_doc("Address", find_warehouse(screen, warehouse)["address"]["name"])
		self.assertEqual(address.address_type, "Shop")
		self.assertEqual(
			[(link.link_doctype, link.link_name) for link in address.links], [("Warehouse", warehouse)]
		)
		self.assertEqual(frappe.parse_json(address.custom_store_location), frappe.parse_json(PIN_GEOJSON))

	def test_a_new_address_is_named_after_its_warehouse(self):
		warehouse = self.create_warehouse(custom_store_pickup=1)

		screen = save_pickup_address(warehouse, self.address_values())

		entry = find_warehouse(screen, warehouse)
		self.assertEqual(entry["address"]["address_title"], entry["warehouse_name"])

	def test_arabic_admin_creates_an_untranslated_pickup_address(self):
		self.assertEqual(frappe.session.user, "Administrator")
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "ar"
		frappe.translate.clear_cache()
		self.addCleanup(frappe.translate.clear_cache)
		self.assertEqual(frappe._("Shop"), "تسوّق")
		warehouse = self.create_warehouse(custom_store_pickup=1)

		screen = save_pickup_address(warehouse, self.address_values())

		entry = find_warehouse(screen, warehouse)
		address = frappe.get_doc("Address", entry["address"]["name"])
		self.assertEqual(address.address_type, "Shop")
		self.assertTrue(address.name.startswith(f"{entry['warehouse_name']}-Shop-"))
		self.assertNotIn(frappe._("Shop"), address.name)
		updated = save_pickup_address(warehouse, self.address_values(city="Jeddah"))
		self.assertEqual(find_warehouse(updated, warehouse)["address"]["name"], address.name)

	def test_saving_again_edits_the_same_address(self):
		warehouse = self.create_warehouse(custom_store_pickup=1)
		first = find_warehouse(save_pickup_address(warehouse, self.address_values()), warehouse)["address"]

		second = find_warehouse(
			save_pickup_address(warehouse, self.address_values(city="Jeddah")), warehouse
		)["address"]

		self.assertEqual(second["name"], first["name"])
		self.assertEqual(second["city"], "Jeddah")
		self.assertEqual(
			frappe.db.count("Dynamic Link", {"link_doctype": "Warehouse", "link_name": warehouse}), 1
		)

	def test_a_pin_sent_as_parsed_geojson_is_stored_as_json(self):
		warehouse = self.create_warehouse(custom_store_pickup=1)

		screen = save_pickup_address(
			warehouse, self.address_values(custom_store_location=frappe.parse_json(PIN_GEOJSON))
		)

		stored = find_warehouse(screen, warehouse)["address"]["custom_store_location"]
		self.assertEqual(frappe.parse_json(stored), frappe.parse_json(PIN_GEOJSON))

	def test_address_lookup_failure_leaves_the_pin_to_the_owner(self):
		with patch("commera.api.admin.settings.make_get_request", side_effect=ConnectionError):
			self.assertEqual(find_address_location("1 Pickup Street, Riyadh"), [])

	def test_address_lookup_returns_every_match_in_order_with_leaflet_bounds(self):
		response = [
			{
				"lat": "24.7136",
				"lon": "46.6753",
				"display_name": "Pickup Street, Riyadh",
				"boundingbox": ["24.70", "24.72", "46.66", "46.68"],
			},
			{"lat": "21.4858", "lon": "39.1925", "display_name": "Pickup Street, Jeddah"},
		]
		with patch("commera.api.admin.settings.make_get_request", return_value=response):
			matches = find_address_location("Pickup Street")

		self.assertEqual(
			matches,
			[
				{
					"label": "Pickup Street, Riyadh",
					"latitude": 24.7136,
					"longitude": 46.6753,
					"bounds": [[24.70, 46.66], [24.72, 46.68]],
				},
				{"label": "Pickup Street, Jeddah", "latitude": 21.4858, "longitude": 39.1925, "bounds": None},
			],
		)

	def test_address_lookup_skips_a_match_without_coordinates(self):
		with patch("commera.api.admin.settings.make_get_request", return_value=[{"display_name": "Nowhere"}]):
			self.assertEqual(find_address_location("Nowhere"), [])
