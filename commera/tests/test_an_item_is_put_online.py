# //// Neoffice — added file (no upstream equivalent)
"""An item of the ERP is put online from its form (webshop_catalog/put_online.py): its product, its Website Items, and
the publish rules, in one gesture; the Item itself says nothing new."""

from unittest.mock import patch

import frappe

from commera import doctype_owner
from commera.api.admin import put_online as button
from commera.platform.roles import COMMERA_ADMIN
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import put_online, shop_listing, website_items

# What may change on it: the mark the webshop writes as long as it is installed, and the date that write leaves.
MARKS = ("published_in_website", "modified", "modified_by")


def make_user(*roles) -> str:
	email = f"put-online-{frappe.generate_hash(length=8)}@example.com"
	user = frappe.get_doc({"doctype": "User", "email": email, "first_name": "Zz", "send_welcome_email": 0})
	user.extend("roles", [{"role": role} for role in roles])
	return user.insert(ignore_permissions=True).name


class PutOnlineCase(MigrationCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		# The rebuild a saved Website Item queues has its own tests: here the gesture alone must do the work.
		queued = patch("commera.webshop_catalog.follow.frappe.enqueue")
		queued.start()
		self.addCleanup(queued.stop)

	def get_flags(self, *item_codes):
		return dict(
			frappe.get_all(
				"Website Item",
				filters={"item_code": ["in", item_codes]},
				fields=["item_code", "published"],
				as_list=True,
			)
		)

	def read_item(self, item_code):
		row = frappe.db.get_value("Item", item_code, "*", as_dict=True)
		return {field: value for field, value in row.items() if field not in MARKS}


class TestAnItemGoesOnline(PutOnlineCase):
	def test_a_simple_item_is_on_sale_at_once(self):
		frappe.clear_messages()

		place = button.put_item_online(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])
		self.assertEqual(self.get_flags(self.plain), {self.plain: 1})
		self.assertFalse(place["has_message"])
		self.assertEqual(place["product"], self.plain)
		self.assertEqual(
			place["website_item"], frappe.db.get_value("Website Item", {"item_code": self.plain})
		)

	def test_the_item_itself_is_unchanged(self):
		before = self.read_item(self.plain)

		button.put_item_online(self.plain)

		self.assertEqual(self.read_item(self.plain), before)

	def test_a_model_goes_online_with_its_variants(self):
		button.put_item_online(self.template)

		self.assertTrue(all(page.is_published for page in self.get_pages(self.template)))
		self.assertEqual(
			self.get_flags(self.template, *self.variants), dict.fromkeys([self.template, *self.variants], 1)
		)

	def test_a_variant_puts_its_model_online(self):
		place = button.put_item_online(self.variants[0])

		self.assertEqual(place["product"], self.template)
		self.assertTrue(any(page.is_published for page in self.get_pages(self.template)))
		# The one asked for alone: the others wait for theirs.
		others = dict.fromkeys(self.variants[1:], 0)
		self.assertEqual(
			self.get_flags(self.template, *self.variants), {self.template: 1, self.variants[0]: 1, **others}
		)

	def test_an_item_without_a_price_stays_a_draft_and_the_person_is_told(self):
		unpriced = self.make_plain_item()
		frappe.clear_messages()

		place = button.put_item_online(unpriced)

		self.assertEqual([page.is_published for page in self.get_pages(unpriced)], [0])
		self.assertEqual(self.get_flags(unpriced), {unpriced: 0})
		self.assertEqual(place["product"], unpriced)
		self.assertIn("Not published", str(frappe.get_message_log()))
		self.assertTrue(place["has_message"], "the form would leave before the reason is read")

	def test_a_disabled_item_is_refused_and_leaves_nothing(self):
		frappe.db.set_value("Item", self.plain, "disabled", 1)

		self.assertRaises(frappe.ValidationError, button.put_item_online, self.plain)

		self.assertEqual(self.get_pages(self.plain), [])
		self.assertEqual(self.get_flags(self.plain), {})

	def test_a_disabled_item_that_has_its_pages_does_not_come_back(self):
		button.put_item_online(self.plain)
		website_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		website_item.published = 0
		website_item.save()
		frappe.db.set_value("Item", self.plain, "disabled", 1)

		self.assertRaises(frappe.ValidationError, button.put_item_online, self.plain)

		self.assertEqual(self.get_flags(self.plain), {self.plain: 0})

	def test_a_disabled_variant_leaves_its_product_alone(self):
		frappe.db.set_value("Item", self.variants[0], "disabled", 1)

		self.assertRaises(frappe.ValidationError, button.put_item_online, self.variants[0])

		self.assertEqual(self.get_flags(self.template, *self.variants), {})

	def test_one_ticked_before_its_product_had_a_page_goes_online(self):
		self.publish(self.plain)

		button.put_item_online(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])
		self.assertEqual(self.get_flags(self.plain), {self.plain: 1})

	def test_a_draft_is_put_back_online_without_a_second_website_item(self):
		button.put_item_online(self.plain)
		website_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		website_item.published = 0
		website_item.save()
		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])

		button.put_item_online(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])
		self.assertEqual(self.count("Website Item", item_code=self.plain), 1)


class TestWhoPutsAnItemOnline(PutOnlineCase):
	def test_an_account_without_a_right_on_website_items_is_refused(self):
		frappe.set_user(make_user("Sales User"))
		self.assertRaises(frappe.PermissionError, button.put_item_online, self.plain)

		frappe.set_user("Administrator")
		self.assertEqual(self.get_pages(self.plain), [])
		self.assertEqual(self.get_flags(self.plain), {})

	def test_a_portal_account_learns_nothing_of_an_item(self):
		frappe.set_user(make_user("Customer"))

		self.assertRaises(frappe.PermissionError, button.get_shop_place, self.plain)
		self.assertRaises(frappe.PermissionError, button.put_item_online, self.plain)

	def test_only_who_opens_the_shop_is_sent_to_its_screen(self):
		button.put_item_online(self.plain)

		frappe.set_user(make_user("Item Manager"))
		self.assertIsNone(button.get_shop_place(self.plain)["product"])
		self.assertTrue(button.get_shop_place(self.plain)["website_item"])

		frappe.set_user(make_user("Item Manager", COMMERA_ADMIN))
		self.assertEqual(button.get_shop_place(self.plain)["product"], self.plain)

	def test_the_person_is_themselves_again_after_a_failure(self):
		person = make_user("Item Manager", "Website Manager")
		frappe.set_user(person)
		frappe.session.sid = session = "zz-put-online-sid"
		with (
			patch("commera.importers.erpnext_items.check_import_settings"),
			patch.object(put_online, "make_product", side_effect=frappe.ValidationError),
		):
			self.assertRaises(frappe.ValidationError, put_online.add_product, self.plain)
		self.assertEqual((frappe.session.user, frappe.session.sid), (person, session))


class TestTheShopsItGoesTo(PutOnlineCase):
	def setUp(self):
		super().setUp()
		if not shop_listing.has_source():
			self.skipTest("no Website Item with shops on this site")
		self.site = frappe.db.get_value("Website Profile", {}, "name")
		if not self.site:
			self.skipTest("this site has no shop to name")

	def get_sites(self, item_code):
		parent = frappe.db.get_value("Website Item", {"item_code": item_code})
		return frappe.get_all(shop_listing.SITES, filters={"parent": parent}, pluck="website_profile")

	def test_the_shops_chosen_are_kept_by_the_website_item_and_its_pages(self):
		button.put_item_online(self.variants[0], sites=frappe.as_json([self.site]))

		self.assertEqual(self.get_sites(self.variants[0]), [self.site])
		self.assertEqual(shop_listing.get_page_shops(self.template), [self.site])

	def test_no_choice_is_every_shop(self):
		button.put_item_online(self.plain, sites="")

		self.assertEqual(self.get_sites(self.plain), [])

	def test_every_shop_chosen_lifts_an_earlier_restriction(self):
		self.publish(self.plain)
		draft = frappe.get_doc("Website Item", {"item_code": self.plain})
		draft.published = 0
		draft.set("neo_website_profiles", [{"website_profile": self.site}])
		draft.save()

		button.put_item_online(self.plain, sites="[]")

		self.assertEqual(self.get_sites(self.plain), [])

	def test_a_variant_of_a_product_on_sale_everywhere_says_so(self):
		button.put_item_online(self.variants[0])
		frappe.clear_messages()

		button.put_item_online(self.variants[1], sites=[self.site])

		self.assertIn("already on sale", str(frappe.get_message_log()))


class TestTheWebsiteItemNeedsNoWebshop(PutOnlineCase):
	def test_an_app_that_owns_the_type_is_enough(self):
		without_webshop = [app for app in frappe.get_installed_apps() if app != "webshop"]
		with patch.object(website_items.frappe, "get_installed_apps", return_value=without_webshop):
			# The question alone: the hooks of a site that has the webshop still name it, and would not find it.
			self.assertTrue(website_items.has_website_items())
		made = website_items.ensure_website_items(self.plain)

		self.assertEqual(len(made), 1)
		self.assertEqual(self.get_flags(self.plain), {self.plain: 0})

	def test_without_the_type_nothing_is_made(self):
		with patch.object(doctype_owner, "is_doctype_loadable", return_value=False):
			self.assertEqual(website_items.ensure_website_items(self.plain), [])

		self.assertEqual(self.get_flags(self.plain), {})

	def test_only_the_missing_ones_are_made(self):
		website_items.make_website_items(self.template, [self.variants[1]])

		self.assertEqual(self.get_flags(self.template, *self.variants), {self.variants[1]: 0})


class TestMakeWebsiteItem(PutOnlineCase):
	def test_it_takes_over_what_the_item_says(self):
		item = frappe.get_doc("Item", self.plain)

		made = put_online.make_website_item(item, save=False)

		self.assertTrue(made.is_new())
		self.assertEqual(made.web_item_name, item.item_name)
		for field in ("item_code", "item_group", "description"):
			self.assertEqual(made.get(field), item.get(field), field)

	def test_it_reads_the_json_a_form_sends(self):
		name, title = put_online.make_website_item(frappe.get_doc("Item", self.plain).as_json())

		self.assertEqual(frappe.db.get_value("Website Item", name, "item_code"), self.plain)
		self.assertEqual(title, frappe.db.get_value("Item", self.plain, "item_name"))

	def test_a_second_one_is_refused(self):
		item = frappe.get_doc("Item", self.plain)
		put_online.make_website_item(item)

		self.assertRaises(frappe.ValidationError, put_online.make_website_item, item)

	def test_the_fullest_warehouse_sells_it(self):
		stock = [frappe._dict(warehouse=self.warehouse, actual_qty=3)]
		with patch.object(put_online, "stock_by_warehouse", return_value=stock):
			made = put_online.make_website_item(frappe.get_doc("Item", self.plain), save=False)

		self.assertEqual(made.website_warehouse, self.warehouse)

	def test_several_images_make_one_slideshow_even_twice(self):
		item = frappe.get_doc("Item", self.plain)
		images = ["/files/zz-one.png", "/files/zz-two.png"]
		with patch.object(put_online, "get_item_images", return_value=images):
			first = put_online.make_slideshow(item, self.plain)
			second = put_online.make_slideshow(item, self.plain)

		self.assertEqual(first, second)
		rows = frappe.get_doc("Website Slideshow", first).slideshow_items
		self.assertEqual([row.image for row in rows], images)

	def test_who_publishes_without_a_right_on_slideshows_gets_one(self):
		item = frappe.get_doc("Item", self.plain)
		images = ["/files/zz-one.png", "/files/zz-two.png"]
		frappe.set_user(make_user("Item Manager", "Stock User"))
		self.assertFalse(frappe.has_permission("Website Slideshow", "create"))

		with patch.object(put_online, "get_item_images", return_value=images):
			self.assertTrue(put_online.make_slideshow(item, self.plain))

	def test_a_slideshow_that_fails_says_nothing_on_the_screen(self):
		def refuse(*_args):
			frappe.throw("No slideshow")

		frappe.clear_messages()
		with (
			patch.object(put_online, "get_item_images", side_effect=refuse),
			patch.object(frappe, "log_error"),
		):
			self.assertIsNone(put_online.make_slideshow(frappe.get_doc("Item", self.plain), self.plain))
		self.assertEqual(frappe.get_message_log(), [])

	def test_a_single_image_makes_no_slideshow(self):
		with patch.object(put_online, "get_item_images", return_value=["/files/zz-one.png"]):
			self.assertIsNone(put_online.make_slideshow(frappe.get_doc("Item", self.plain), self.plain))
