# //// Neoffice — added file (no upstream equivalent): the reviews and wishlists of the old shop.
import frappe

# //// Neoffice — our M1-M5 test lives in test_webshop_catalog_migration.py (upstream owns test_webshop_migration.py).
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import migration

FIRST = "2020-01-01 10:00:00"
LATER = "2020-02-01 10:00:00"


class TestPastReviewsAndWishes(MigrationCase):
	def setUp(self):
		super().setUp()
		self.publish(self.template, *self.variants)
		self.shopper = self.make_shopper()
		self.run_migration("products")
		# One colour page selling both sizes.
		self.page = frappe.db.get_value("Color Size Item", {"item_code": self.variants[0]}, "parent")
		frappe.db.set_value("Color Size Item", {"item_code": self.variants[1]}, "parent", self.page)

	def make_shopper(self):
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"zz-{frappe.generate_hash(length=8)}@example.com",
				"first_name": "Old Shopper",
				"send_welcome_email": 0,
				"user_type": "Website User",
			}
		).insert(ignore_permissions=True)
		return user.name

	def old_review(self, item_code, rating, comment, when=FIRST):
		doc = frappe.get_doc(
			{
				"doctype": "Item Review",
				"item": item_code,
				"user": self.shopper,
				"rating": rating,
				"review_title": comment,
				"comment": comment,
				"verified_purchase": 1,
			}
		)
		doc.name = f"ZZ-REV-{frappe.generate_hash(length=8)}"
		doc.creation = doc.modified = when
		doc.db_insert()

	def old_wishes(self, *item_codes):
		wishlist = frappe.get_doc({"doctype": "Wishlist", "user": self.shopper})
		for item_code in item_codes:
			wishlist.append("items", {"item_code": item_code})
		wishlist.insert(ignore_permissions=True, ignore_mandatory=True)

	def reviews(self):
		return frappe.get_all(
			"Product Review",
			filters={"owner": self.shopper},
			fields=[
				"variant",
				"rating",
				"comment",
				"purchased_item",
				"verified_purchase",
				"is_published",
				"creation",
			],
		)

	def wishes(self):
		return frappe.get_all("Commera Wishlist Item", filters={"user": self.shopper}, pluck="product")

	def rating_of_page(self):
		return frappe.db.get_value("Style Attribute Variant", self.page, ["average_rating", "review_count"])

	def test_a_review_of_one_size_is_shown_on_the_page_that_sells_it(self):
		self.old_review(self.variants[0], 0.8, "Fits well")

		self.run_migration("reviews")

		[review] = self.reviews()
		self.assertEqual(review.variant, self.page)
		self.assertEqual(review.rating, 4)
		self.assertEqual(review.purchased_item, self.variants[0])
		self.assertEqual((review.verified_purchase, review.is_published), (1, 1))
		self.assertEqual(str(review.creation), FIRST)
		self.assertEqual(self.rating_of_page(), (4.0, 1))

	def test_one_shopper_keeps_one_review_a_page_the_latest(self):
		self.old_review(self.variants[0], 0.2, "Too small")
		self.old_review(self.variants[1], 1.0, "The next size is right", when=LATER)

		self.run_migration("reviews")
		self.run_migration("reviews")

		[review] = self.reviews()
		self.assertEqual(review.comment, "The next size is right")
		self.assertEqual(self.rating_of_page(), (5.0, 1))

	def test_a_review_that_cannot_be_placed_is_counted_and_left_out(self):
		self.old_review(self.plain, 0.6, "Nobody sells this any more")
		self.old_review(self.variants[0], 0, "No stars")

		report = self.run_migration("reviews")

		self.assertEqual(report["reviews"]["left_out"], 2)
		self.assertEqual(self.reviews(), [])

	def test_two_sizes_wished_for_are_one_wish_for_the_page(self):
		self.old_wishes(self.variants[0], self.variants[1])

		self.run_migration("reviews")
		self.run_migration("reviews")

		self.assertEqual(self.wishes(), [self.page])

	def test_rolling_back_takes_them_away_again(self):
		self.old_review(self.variants[0], 0.8, "Fits well")
		self.old_wishes(self.variants[0])
		self.run_migration("reviews")
		self.assertEqual(len(self.reviews()), 1)

		migration.rollback(["reviews"])

		self.assertEqual(self.reviews(), [])
		self.assertEqual(self.wishes(), [])
		self.assertEqual(self.rating_of_page(), (0.0, 0))
