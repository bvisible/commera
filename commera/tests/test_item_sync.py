# //// Neoffice — added file (no upstream equivalent)
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import hooks
from commera.webshop_catalog import item_sync

BEFORE = {"item_code": "ZZ-CUT", "item_name": "Cut", "item_group": "Services", "disabled": 0}


class TestTheWebsiteItemFollowsItsItem(IntegrationTestCase):
	def follow(self, ignore_permissions=None, website_item="WEB-1", known_fields=None, **changes):
		"""What was saved on the Website Item, one entry a save, when its item takes these changes."""
		saved = []
		page = MagicMock(flags=frappe._dict())
		page.save.side_effect = lambda: saved.append(
			(page.update.call_args.args[0], page.flags.ignore_permissions)
		)
		item = frappe._dict(BEFORE, **changes)
		item.flags = frappe._dict(ignore_permissions=ignore_permissions)
		item.get_doc_before_save = lambda: frappe._dict(BEFORE)
		meta = MagicMock()
		meta.has_field.side_effect = lambda field: known_fields is None or field in known_fields
		with (
			patch.object(item_sync.frappe, "db", MagicMock(**{"exists.return_value": website_item})),
			patch.object(item_sync.frappe, "get_meta", return_value=meta),
			patch.object(item_sync.frappe, "get_doc", return_value=page),
		):
			item_sync.follow_item(item)
		return saved

	def test_a_new_name_and_a_new_group_reach_it_in_one_save(self):
		saved = self.follow(item_name="Cut and brushing", item_group="Hair")

		self.assertEqual(saved, [({"item_name": "Cut and brushing", "item_group": "Hair"}, None)])

	def test_an_item_disabled_goes_off_sale(self):
		self.assertEqual(self.follow(disabled=1), [({"published": False}, None)])

	def test_a_change_the_shop_does_not_show_saves_nothing(self):
		self.assertEqual(self.follow(safety_stock=4), [])

	def test_an_item_without_a_website_item_saves_nothing(self):
		self.assertEqual(self.follow(website_item=None, item_name="Other"), [])

	def test_a_field_this_site_does_not_have_yet_is_left_out(self):
		saved = self.follow(known_fields=["item_name"], item_name="Other", condition_grade="A")

		self.assertEqual(saved, [({"item_name": "Other"}, None)])

	def test_it_is_saved_with_the_authority_the_item_was_saved_with(self):
		self.assertEqual(self.follow(ignore_permissions=True, item_name="Other")[0][1], True)

	def test_a_deleted_item_is_taken_off_sale_without_reading_it(self):
		rows = [frappe._dict(name="WEB-1", item_group="Hair")]
		db = MagicMock()
		with patch.object(item_sync.frappe, "db", db), patch.object(frappe, "get_all", return_value=rows):
			self.assertEqual(item_sync.take_deleted_item_off_sale(frappe._dict(name="ZZ-CUT")), rows)

		db.set_value.assert_called_once_with("Website Item", "WEB-1", "published", 0, update_modified=False)


class TestWhoDoesIt(IntegrationTestCase):
	def play(self, apps, loadable=True):
		done = []
		with (
			patch.object(item_sync.frappe, "get_installed_apps", return_value=apps),
			patch.object(item_sync, "has_website_items", return_value=loadable),
			patch.object(item_sync, "follow_item", side_effect=lambda doc: done.append("follow")),
			patch.object(
				item_sync, "take_deleted_item_off_sale", side_effect=lambda doc: done.append("take off")
			),
		):
			for event in ("on_update", "after_delete"):
				methods = hooks.doc_events["Item"].get(event, [])
				for method in [methods] if isinstance(methods, str) else methods:
					if method.startswith(item_sync.__name__):
						frappe.get_attr(method)(frappe._dict(name="ZZ-CUT"), event)
		return done

	def test_the_webshop_does_it_while_it_is_installed(self):
		self.assertEqual(self.play(["frappe", "erpnext", "webshop", "commera"]), [])

	def test_commera_does_it_once_the_webshop_is_gone(self):
		self.assertEqual(self.play(["frappe", "erpnext", "commera"]), ["follow", "take off"])

	def test_nobody_does_it_where_there_is_no_website_item(self):
		self.assertEqual(self.play(["frappe", "erpnext", "commera"], loadable=False), [])
