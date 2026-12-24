# //// Neoffice — added file (no upstream equivalent)

# The most units of an item a line of the cart takes, where a buyer counts them: the pages stop there and say it, with
# the number the merchant set. The counters themselves are packages/storefront/test/line-limit.test.js.

import frappe
from bs4 import BeautifulSoup

from commera import sdk
from commera.commera_ecommerce.doctype.commera_cart.commera_cart import MAX_LINE_QUANTITY
from commera.shop_themes.render import render_themed_template
from commera.tests.test_card_buttons import DrawnCardCase
from commera.tests.test_product_page import PageCase
from commera.tests.test_storefront_stays_light import render_head
from commera.tests.test_webshop_storefront_pages import render_section

SAID = "You can add at most {0} of an item."


def read_limit(html):
	"""The sentence a page keeps ready for its counter, and nothing when it has none."""
	# Not `select`: on Python 3.11 and later it leaves out what is in a <template>, where the window of a size sits.
	said = BeautifulSoup(str(html), "html.parser").find_all(attrs={"x-show": "at_line_limit"})
	# The window of a size sits in a <template>, whose words get_text leaves out.
	return [line.decode_contents().strip() for line in said]


class TestTheLimitOfALine(PageCase):
	def set_limit(self, quantity):
		frappe.db.set_single_value("Commera Settings", "max_cart_line_quantity", quantity)
		self.forget_settings()

	def test_every_page_tells_its_counters_the_number_the_cart_keeps(self):
		for limit, told in ((250, 250), (0, MAX_LINE_QUANTITY)):
			with self.subTest(limit=limit):
				self.set_limit(limit)
				self.assertIn(f'data-line-limit="{told}"', render_head("Light"))

	def test_the_product_page_says_the_number_of_the_merchant(self):
		self.set_limit(250)
		self.assertEqual(read_limit(render_section(self.get_product())), [SAID.format(250)])

	def test_the_choice_from_a_card_says_it_too(self):
		self.set_limit(12)
		html = render_themed_template("theme://components/card_choice.html", {"commera": sdk})
		self.assertEqual(read_limit(html), [SAID.format(12)])


class TestTheCounterOfACard(DrawnCardCase):
	def test_the_list_view_says_it_and_a_card_without_a_counter_does_not(self):
		self.keep_one_size()
		listed = self.draw(arguments=", quantity=true")

		self.assertEqual(read_limit(listed), [SAID.format(MAX_LINE_QUANTITY)])
		self.assertTrue(listed.select('.card-quantity [\\@click="add_one()"]'))
		self.assertEqual(read_limit(self.draw()), [])
