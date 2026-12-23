# //// Neoffice — added file (no upstream equivalent): the photos and films a seller sets on the product's page are what the
# //// shop shows, and the Website Item the product follows never puts the former ones back.

import frappe

from commera.api.admin.catalog import (
	add_product_images,
	delete_product,
	get_product,
	move_product_image,
	remove_product_image,
	set_variant_published,
	update_product,
)
from commera.api.admin.product_sheet import save_product_photo, save_product_sheet
from commera.tests.test_admin_product_like_erp import MERCHANT
from commera.tests.test_admin_product_sheet import COLOURS, ProductSheetCase
from commera.webshop_catalog.listing import get_image_positions

# A picture of one dot: what a photo is does not matter here, that its file exists does.
DOT = (
	b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
	b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class ProductMediaCase(ProductSheetCase):
	def upload(self, count=1, extension="png", content=DOT):
		urls = []
		for _index in range(count):
			file = frappe.get_doc(
				{
					"doctype": "File",
					"file_name": f"photo-{frappe.generate_hash(length=8)}.{extension}",
					# Each its own bytes: Frappe gives two equal files one address.
					"content": content + frappe.generate_hash(length=8).encode(),
					"is_private": 0,
				}
			).insert(ignore_permissions=True)
			self.addCleanup(frappe.delete_doc, "File", file.name, ignore_permissions=True, force=True)
			urls.append(file.file_url)
		return urls

	def drawing_and_phone_photo(self):
		(drawing,) = self.upload(extension="svg", content=b'<svg xmlns="http://www.w3.org/2000/svg"/>')
		(phone,) = self.upload(extension="heic", content=b"\x00\x00\x00\x18ftypheic")
		return drawing, phone

	def add_photo(self, item_code, *urls):
		add_product_images(self.page_of(item_code), list(urls))

	def photos(self, page):
		filters = {"parent": page, "parenttype": "Style Attribute Variant"}
		return frappe.get_all("Website Slideshow Item", filters=filters, pluck="image", order_by="idx")


class TestTheFilesOfAProduct(ProductMediaCase):
	needs_webshop = False

	def test_a_file_that_is_no_picture_is_refused_whatever_its_name(self):
		page = self.page_of(self.online())
		(text,) = self.upload(content=b"a letter, named as a photo ")
		drawing, phone = self.drawing_and_phone_photo()
		frappe.set_user(MERCHANT)

		with self.assertRaises(frappe.ValidationError):
			add_product_images(page, [text])
		self.assertEqual(self.photos(page), [])

		add_product_images(page, [drawing, phone])
		self.assertEqual(self.photos(page), [drawing, phone])


class TestThePhotosOfAProduct(ProductMediaCase):
	def media(self, item_code, page):
		return get_product(item_code)["media"][page]

	def test_photos_changed_here_stay_when_the_website_item_changes(self):
		item_code = self.online()
		page = self.page_of(item_code)
		former, first, second, third = self.upload(4)
		self.write_on_website_item(item_code, website_image=former)
		self.follow(item_code)
		self.assertEqual(self.photos(page), [former])

		add_product_images(page, [first, second, third])
		remove_product_image(page, former)
		move_product_image(page, third, 0)
		self.follow(item_code)

		self.assertEqual(self.photos(page), [third, first, second])
		self.assertEqual(self.shown(item_code)["images"], [third, first, second])

	def test_a_product_is_still_saved_when_no_small_copy_of_its_cover_can_be_drawn(self):
		item_code = self.online()
		page = self.page_of(item_code)
		drawing, phone = self.drawing_and_phone_photo()
		frappe.set_user(MERCHANT)

		for cover in (drawing, phone):
			add_product_images(page, [cover])
			title = f"Named after {frappe.generate_hash(length=6)}"
			update_product(item_code, title=title)
			row = frappe.db.get_value(
				"Website Item", {"item_code": item_code}, ["web_item_name", "website_image"], as_dict=True
			)
			self.assertEqual((row.web_item_name, row.website_image), (title, cover))
			remove_product_image(page, cover)

	def test_what_a_photo_shows_is_read_to_who_cannot_see_it(self):
		item_code = self.online()
		page = self.page_of(item_code)
		cover, other = self.upload(2)
		add_product_images(page, [cover, other])

		save_product_photo(page, cover, description="  A carafe,\n half full ")
		save_product_photo(page, other, description="Its cork")
		self.follow(item_code)
		self.assertEqual(self.shown(item_code)["image_alts"], ["A carafe, half full", "Its cork"])

		save_product_photo(page, cover, description="")
		self.follow(item_code)
		self.assertEqual(
			[photo["description"] for photo in self.media(item_code, page)["photos"]], ["", "Its cork"]
		)

	def test_the_point_a_crop_keeps_is_each_page_s_own(self):
		item_code = self.online(options=COLOURS)
		black, white = [variant["name"] for variant in get_product(item_code)["variants"]]
		for page in (black, white):
			add_product_images(page, self.upload())
		self.write_on_website_item(item_code, image_focus="Left")
		self.follow(item_code)

		save_product_photo(black, self.photos(black)[0], focus="Top")
		self.follow(item_code)

		self.assertEqual(get_image_positions([black])[black], "center top")
		self.assertNotEqual(self.media(item_code, white)["focus"], "Top")
		save_product_photo(black, self.photos(black)[0], focus="Center")
		self.follow(item_code)
		self.assertEqual(self.media(item_code, black)["focus"], "Center")
		with self.assertRaises(frappe.ValidationError):
			save_product_photo(black, self.photos(black)[0], focus="Middle")

	def test_a_replaced_photo_keeps_its_place_and_its_words(self):
		item_code = self.online()
		page = self.page_of(item_code)
		cover, other, new = self.upload(3)
		add_product_images(page, [cover, other])
		save_product_photo(page, cover, description="A carafe")

		save_product_photo(page, cover, replaced_by=new)
		self.follow(item_code)

		self.assertEqual(self.photos(page), [new, other])
		self.assertEqual(self.media(item_code, page)["photos"][0]["description"], "A carafe")
		with self.assertRaises(frappe.ValidationError):
			save_product_photo(page, new, replaced_by=other)
		with self.assertRaises(frappe.ValidationError):
			save_product_photo(page, new, replaced_by="/files/nobody-has-this.png")
		with self.assertRaises(frappe.DoesNotExistError):
			save_product_photo(page, cover, description="Gone")

	def test_a_colour_taken_off_sale_keeps_its_photos(self):
		item_code = self.online(options=COLOURS)
		black, white = [variant["name"] for variant in get_product(item_code)["variants"]]
		of_black, of_white = self.upload(2)
		add_product_images(black, [of_black])
		add_product_images(white, [of_white])
		self.write_on_website_item(item_code, website_image=of_black)

		frappe.set_user(MERCHANT)
		set_variant_published(white, 0)
		self.follow(item_code)

		self.assertEqual((self.photos(black), self.photos(white)), ([of_black], [of_white]))

	def test_a_product_leaves_with_the_copies_of_its_photos(self):
		item_code = self.online()
		page = self.page_of(item_code)
		add_product_images(page, self.upload(2))
		self.assertTrue(frappe.db.exists("Website Slideshow", page))

		delete_product(item_code)

		self.assertFalse(frappe.db.exists("Website Slideshow", page))

	def test_the_films_of_the_gallery_are_set_here_and_stay(self):
		item_code = self.online()
		film = self.upload(extension="mp4", content=b"\x00\x00\x00\x18ftypmp42")[0]
		videos = [
			{"title": "How it is blown", "url": "https://youtu.be/dQw4w9WgXcQ", "poster": ""},
			{"title": "The workshop", "url": film, "poster": self.upload()[0]},
		]

		save_product_sheet(item_code, {"videos": videos, "tabs": [{"title": "Care", "content": "Dry"}]})
		self.follow(item_code)

		self.assertEqual(self.sheet(item_code)["videos"], videos)
		content = self.shown(item_code)["content"]
		self.assertEqual([video["is_file"] for video in content["videos"]], [False, True])
		self.assertEqual(content["tabs"][0]["title"], "Care")
		save_product_sheet(item_code, {"videos": []})
		self.follow(item_code)
		self.assertEqual(self.sheet(item_code)["videos"], [])
		for refused in ("", "ftp://example.com/film", "/files/nobody-has-this.mp4", self.upload()[0]):
			with self.assertRaises(frappe.ValidationError):
				save_product_sheet(item_code, {"videos": [{"title": "Film", "url": refused}]})
