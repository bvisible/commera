# //// Neoffice — added file (no upstream equivalent)
"""The patch that files the collections must leave an empty category tree alone."""

from unittest.mock import patch

from frappe.tests import UnitTestCase

from commera.patches import move_collections_under_store_collections as store_collections_patch


class TestStoreCollectionsPatch(UnitTestCase):
	def test_no_category_tree_yet_makes_no_group(self):
		with (
			patch.object(store_collections_patch, "get_root_of", return_value=None),
			patch.object(store_collections_patch, "add_to_store_collections") as add,
		):
			store_collections_patch.execute()

		add.assert_not_called()

	def test_an_existing_tree_gets_the_collections_parent(self):
		with (
			patch.object(store_collections_patch, "get_root_of", return_value="All Item Groups"),
			patch.object(store_collections_patch, "get_product_item_groups", return_value=[]),
			patch.object(store_collections_patch, "add_to_store_collections") as add,
		):
			store_collections_patch.execute()

		add.assert_called_once_with([])
