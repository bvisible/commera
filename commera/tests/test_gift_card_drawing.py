# //// Neoffice — added file (no upstream equivalent). The gift card the shop draws (commera_loyalty/card_art.py).
"""It keeps the shop's logo as it is, reads whatever the colour, and the page that sells it says only what is true."""

import io
import re
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.storefront import neo_gift_card
from commera.commera_loyalty import card_art, card_look, card_page
from commera.commera_loyalty.product import get_gift_card_offer, get_gift_card_offer_of
from commera.tests.test_gift_card_sales import CARD_ITEM, offer_cards

READS, LARGE_READS = 4.5, 3
COLOURS = ("#2F6B4F", "#141414", "#FFFFFF", "#FFD400", "#F55D1A", "#7C3AED", "#9CA3AF", "#0B1F3A")
LOGO = {"href": "data:image/png;base64,AAAA", "width": 300, "height": 60, "plate": None}


def look(colour="#2F6B4F", model=card_art.RIBBON, **values):
	return {"name": "ZZ Shop", "model": model, "photo": None, "colour": colour, **values}


def draw(amount=50, small=False, alive=False, **values):
	return card_art.draw_card(
		look(**values), amount, f"CHF {amount:.2f}", "Gift card", uid="zz", small=small, alive=alive
	)


class TestTheDrawing(IntegrationTestCase):
	def test_the_words_read_on_every_colour_a_shop_can_have(self):
		for colour in COLOURS:
			for marks in ([], ["#161616"], ["#FFFFFF"], ["#E11D48", "#1D4ED8"]):
				palette = card_art.get_palette(colour, marks)
				with self.subTest(colour=colour, marks=marks):
					self.assertGreaterEqual(card_art.contrast(palette["ground"], palette["ink"]), READS)

	def test_a_logo_the_ground_would_swallow_gets_a_plate_and_is_never_recoloured(self):
		for colour in COLOURS:
			for marks in (["#161616"], ["#FFFFFF"], ["#E11D48", "#FFFFFF", "#161616"]):
				palette = card_art.get_palette(colour, marks)
				under = palette["plate"] or palette["ground"]
				seen = max(card_art.contrast(under, mark) for mark in marks)
				with self.subTest(colour=colour, marks=marks):
					self.assertGreaterEqual(seen, LARGE_READS)
		html = draw(logo=LOGO, marks=["#161616"])
		self.assertIn(LOGO["href"], html)
		self.assertNotIn("<filter", html)

	def test_a_shop_without_a_logo_writes_its_name_even_a_long_one(self):
		name = "Zz <Manufacture> & Compagnie des Horlogers du Haut-Plateau"
		html = draw(name=name)
		self.assertNotIn("<Manufacture>", html)
		self.assertIn("&lt;Manufacture&gt;", re.sub(r"</?tspan[^>]*>", "", html))

	def test_two_cards_on_a_page_never_share_a_name_inside(self):
		first, second = card_look.draw_gift_card(50), card_look.draw_gift_card(50)
		names = [set(re.findall(r'\bid="([^"]+)"', html)) for html in (first, second)]
		self.assertTrue(names[0])
		self.assertFalse(names[0] & names[1])

	def test_every_frame_of_a_model_has_the_same_shapes(self):
		"""The page goes from one to the next number by number (scripts/gift_card.js)."""
		for model in (card_art.RIBBON, card_art.WAVES, card_art.CONFETTI):
			frames = [
				card_art.draw_frame(look(model=model), amount, f"CHF {amount}", "Gift card")
				for amount in (10, 50, 100, 500, 1250)
			]
			counts = {len(re.findall(r"-?\d*\.?\d+", frame["drawing"])) for frame in frames}
			with self.subTest(model=model):
				self.assertEqual(len(counts), 1)
				self.assertEqual(len({frame["drawing"] for frame in frames[:4]}), 4)

	def test_the_card_of_an_email_is_a_picture(self):
		from PIL import Image

		from commera.commera_loyalty.card_image import SCALE, get_card_png

		picture = Image.open(io.BytesIO(get_card_png(50)))
		self.assertEqual(picture.format, "PNG")
		self.assertEqual(picture.size, (card_art.WIDTH * SCALE, card_art.HEIGHT * SCALE))
		self.assertGreater(len(picture.convert("RGB").getcolors(1 << 24)), 100, "an empty drawing")


class TestTheLook(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		offer_cards()
		card_look.forget_pictures()
		self.addCleanup(card_look.forget_pictures)

	def set(self, **values):
		settings = frappe.get_single("Commera Gift Card Settings")
		settings.update(values)
		settings.save(ignore_permissions=True)
		frappe.local.request_cache.clear()  # one request, one look

	def add_logo(self, colour, ground=None, private=0) -> str:
		from PIL import Image

		image = Image.new("RGBA", (400, 120), ground or (0, 0, 0, 0))
		for left, right in ((40, 120), (280, 360)):  # two signs, with a gap between them
			image.paste(colour, (left, 40, right, 80))
		out = io.BytesIO()
		image.save(out, "PNG")
		file = {
			"doctype": "File",
			"file_name": f"zz-{frappe.generate_hash(length=8)}.png",
			"is_private": private,
		}
		return frappe.get_doc({**file, "content": out.getvalue()}).insert(ignore_permissions=True).file_url

	def test_the_card_follows_the_shops_colour_until_the_merchant_writes_his(self):
		site = {"name": "ZZ Shop", "logo": None, "colour": "#abc"}
		with patch.object(card_look, "get_site_look", return_value=site):
			self.set(card_colour=None)
			self.assertEqual(card_look.get_look()["colour"].lower(), "#aabbcc")
			self.set(card_colour="#123456")
			self.assertEqual(card_look.get_look()["colour"], "#123456")
			self.set(card_colour=None)
			site["colour"] = "url(javascript:alert(1))"
			self.assertEqual(card_look.get_look()["colour"], card_art.INK, "only a colour is a colour")

	def test_a_logo_gives_its_colours_and_loses_its_empty_borders(self):
		kept = card_look.read_logo(self.add_logo((22, 22, 22, 255)))
		self.assertEqual((kept["logo"]["width"], kept["logo"]["height"]), (320, 40))
		self.assertEqual(kept["marks"], ["#161616"])
		self.assertIsNone(kept["logo"]["plate"])

	def test_a_logo_on_its_own_ground_keeps_it(self):
		kept = card_look.read_logo(self.add_logo((22, 22, 22, 255), (255, 0, 0, 255)))
		self.assertEqual(kept["logo"]["plate"], "#ff0000")

	def test_a_logo_nobody_can_read_leaves_the_name(self):
		with patch.object(card_look, "read_file", return_value=b"not a picture"):
			self.assertIsNone(card_look.read_logo("/files/zz-broken.png"))
		self.assertIsNone(card_look.read_logo("https://elsewhere.example/logo.png"), "nothing is fetched")

	def test_a_logo_cut_to_its_letters_is_no_block(self):
		"""An N fills the four corners of its picture, but leaves its edge open between them."""
		from PIL import Image

		for size, legs in (((300, 300), ((0, 60), (240, 300))), ((400, 100), ((0, 40), (360, 400)))):
			image = Image.new("RGBA", size, (0, 0, 0, 0))
			for left, right in legs:
				image.paste((22, 22, 22, 255), (left, 0, right, size[1]))
			with self.subTest(size=size):
				self.assertIsNone(card_look.get_own_ground(image))

	def test_a_block_that_does_not_fill_its_file_is_still_a_block(self):
		from PIL import Image

		image = Image.new("RGBA", (500, 500), (0, 0, 0, 0))
		image.paste((255, 255, 255, 255), (50, 180, 450, 320))
		image.paste((22, 22, 22, 255), (120, 230, 380, 270))
		out = io.BytesIO()
		image.save(out, "PNG")
		with patch.object(card_look, "read_file", return_value=out.getvalue()):
			kept = card_look.read_logo("/files/zz-block.png")
		self.assertEqual(kept["logo"]["plate"], "#ffffff")
		self.assertEqual((kept["logo"]["width"], kept["logo"]["height"]), (400, 140))

	def test_a_photo_that_is_gone_or_unreadable_goes_back_to_the_ribbon(self):
		self.set(card_model=card_art.PHOTO, card_photo=None)
		self.assertEqual(card_look.get_look()["model"], card_art.RIBBON)
		self.set(card_photo=self.add_logo((200, 90, 30, 255), (30, 30, 30, 255)))
		self.assertEqual(card_look.get_look()["model"], card_art.PHOTO)
		for broken in ({"return_value": b"not a picture"}, {"side_effect": OSError("gone")}):
			card_look.forget_pictures()
			frappe.local.request_cache.clear()
			with self.subTest(broken=broken), patch.object(card_look, "read_file", **broken):
				self.assertEqual(card_look.get_look()["model"], card_art.RIBBON)
				self.assertIn("<svg", card_look.draw_gift_card(50))

	def test_the_photo_a_merchant_uploads_as_private_is_drawn_and_a_private_logo_is_not(self):
		url = self.add_logo((200, 90, 30, 255), (30, 30, 30, 255), private=1)
		self.assertTrue(url.startswith("/private/files/"))
		photo = card_look.read_photo(url)
		self.assertTrue(photo["href"].startswith("data:image/jpeg"))
		self.assertTrue(photo["small_href"].startswith("data:image/jpeg"))
		self.assertIsNone(card_look.read_logo(url))

	def test_a_shop_without_a_name_still_draws_its_card(self):
		self.assertIn("<svg", draw(name=""))


class TestThePage(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		offer_cards()
		self.product = {"currency": "CHF", "content": {}, "variants": [{"id": CARD_ITEM}]}

	def set(self, **values):
		settings = frappe.get_single("Commera Gift Card Settings")
		settings.update(values)
		settings.save(ignore_permissions=True)

	def describe(self):
		return card_page.describe_gift_card_page(self.product, get_gift_card_offer())

	def test_a_list_draws_the_card_until_the_merchant_gives_it_a_photo(self):
		tile = {"image": None, "item_code": CARD_ITEM}
		self.assertIn('class="gift-card"', card_page.draw_card_tile(tile))
		self.assertIsNone(card_page.draw_card_tile({**tile, "image": "/files/zz.jpg"}))
		self.assertIsNone(card_page.draw_card_tile({**tile, "item_code": "ZZ-NOT-A-CARD"}))
		self.assertIsNone(card_page.draw_card_tile({**tile, "item_code": None}))
		amounts = get_gift_card_offer()["amounts"]
		with patch.object(card_page, "draw_gift_card") as draw:
			for price in (
				amounts[0],
				amounts[0] - 0.5,
				None,
			):  # its price, one that is no amount, a hidden one
				card_page.draw_card_tile({**tile, "price": price})
		self.assertEqual([call.args[0] for call in draw.call_args_list], [amounts[0], amounts[1], amounts[1]])

	def test_only_the_cards_own_page_is_drawn(self):
		self.assertTrue(get_gift_card_offer_of(self.product))
		self.assertIsNone(get_gift_card_offer_of({**self.product, "variants": [{"id": "ZZ-OTHER"}]}))
		self.assertIsNone(get_gift_card_offer_of(None))

	def test_the_validity_said_is_the_one_the_card_will_have(self):
		for months, said in {
			0: "No end date",
			1: "1 month",
			18: "18 months",
			12: "1 year",
			60: "5 years",
		}.items():
			self.set(valid_months=months)
			page = self.describe()
			with self.subTest(months=months):
				self.assertIn(said, dict(page["promises"])["clock"])
				self.assertIn(said, page["conditions"][0])

	def test_the_till_is_named_only_where_one_takes_the_card(self):
		for at_till in (True, False):
			with patch.object(card_page, "is_taken_at_till", return_value=at_till):
				page = self.describe()
			told = " ".join([page["introduction"], *page["steps"]])
			with self.subTest(at_till=at_till):
				self.assertEqual("till" in told or "in the store" in told, at_till)

	def test_a_visitor_asks_for_a_card_the_shop_sells_and_no_other(self):
		self.set(allow_custom_amount=1, min_amount=20, max_amount=200)
		frappe.set_user("Guest")
		frame = neo_gift_card.get_frame(75.5, "CHF")
		self.assertEqual(frame["amount"], 75.5)
		self.assertIn("75.50", re.sub(r"<[^>]+>", "", frame["words"]))
		for amount in (19.99, 200.01, 0, -50):
			with self.subTest(amount=amount), self.assertRaises(frappe.ValidationError):
				neo_gift_card.get_frame(amount, "CHF")

	def test_a_visitor_asks_for_nothing_where_amounts_are_fixed(self):
		self.set(allow_custom_amount=0)
		frappe.set_user("Guest")
		with self.assertRaises(frappe.ValidationError):
			neo_gift_card.get_frame(50, "CHF")

	def test_the_line_of_a_card_shows_the_card(self):
		lines = [
			{"item_code": CARD_ITEM, "attributes": {"gift_card_amount": "50"}, "gift_card_worth": 45.0},
			{"item_code": "ZZ-OTHER", "attributes": {"gift_card_amount": "50"}},
		]
		card_page.add_card_looks(lines)
		self.assertIn("<svg", lines[0]["gift_card"]["drawing"])
		self.assertIn(
			"45.00", lines[0]["gift_card"]["notes"][0], "what the card will hold, not what was asked"
		)
		self.assertNotIn("gift_card", lines[1])
