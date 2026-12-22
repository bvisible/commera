# //// Neoffice — added file (no upstream equivalent)

# A photo taken on white takes the grey of its frame; a photo of a room is left as it is.

import os

import frappe
from frappe.tests import UnitTestCase
from PIL import Image, ImageDraw

from commera.sdk.format import get_public_path
from commera.webshop_catalog.photo_ground import CACHE_KEY, has_white_ground, is_on_white

GLASS = (60, 90, 110)


def draw(ground, product=(250, 200, 750, 1000), mode="RGB"):
	image = Image.new(mode, (1000, 1200), ground)
	ImageDraw.Draw(image).rectangle(product, fill=GLASS)
	return image


class TestOnWhite(UnitTestCase):
	def test_a_product_photographed_on_white(self):
		self.assertTrue(is_on_white(draw("white")))

	def test_a_product_cut_by_the_edge_of_its_photo(self):
		self.assertTrue(is_on_white(draw("white", product=(100, 300, 900, 1200))))

	def test_a_photo_of_a_room_is_left_alone(self):
		self.assertFalse(is_on_white(draw((236, 229, 218))))

	def test_a_room_with_a_white_wall_is_left_alone(self):
		self.assertFalse(is_on_white(draw("white", product=(0, 700, 1000, 1200))))

	def test_the_grey_of_the_frame_is_not_white(self):
		self.assertFalse(is_on_white(draw((244, 244, 244))))

	def test_a_product_already_cut_out_needs_nothing(self):
		self.assertFalse(is_on_white(draw((255, 255, 255, 0), mode="RGBA")))


class TestAFile(UnitTestCase):
	def save(self, name, image):
		path = f"/files/zz-ground-{frappe.generate_hash(length=8)}-{name}"
		target = get_public_path(path)
		self.addCleanup(lambda: os.path.exists(target) and os.remove(target))
		self.addCleanup(lambda: frappe.cache.hdel(CACHE_KEY, path))
		image.save(target)
		return path

	def test_a_photo_is_read_once(self):
		path = self.save("front.jpg", draw("white"))
		self.assertTrue(has_white_ground(path))

		os.remove(get_public_path(path))
		self.assertTrue(has_white_ground(path))

	def test_a_photo_that_cannot_be_read_never_breaks_the_page(self):
		path = self.save("broken.jpg", draw("white"))
		with open(get_public_path(path), "wb") as broken:
			broken.write(b"not a picture")

		self.assertFalse(has_white_ground(path))

	def test_a_photo_of_another_site_is_not_read(self):
		self.assertFalse(has_white_ground("https://pictures.example.test/front.jpg"))
		self.assertFalse(has_white_ground("/files/zz-ground-missing.jpg"))
		self.assertFalse(has_white_ground(None))
