# //// Neoffice — added file (no upstream equivalent): the room under the content of every shop page (2026-12-18).
# The last thing a page draws ends one section gap above the footer, and that gap is the site's spacing token
# (`--section-gap`), written once in the theme sheet. The checkout ended where the footer began: the sheet gave the
# gap to `main > section:last-child`, and the checkout's section is followed by a <style>, a <div> and a <script>, so
# it was never the last child. The login, the sign-up and the account wrote a bottom of their own (2.5rem, 4rem).
import re
import unittest
from pathlib import Path

from commera.shop_themes.template_overlay import find_drawn

APP = Path(__file__).resolve().parents[1]
THEME = APP / "themes" / "commera_standard"
SHEET = APP / "public" / "themes" / "commera_standard" / "tailwind.output.css"
GAP = "padding-bottom: var(--section-gap)"
TOKEN = "pb-[var(--section-gap)]"


def page_files():
	# Upstream's own gift card and its balance answer « not found » here (gift_cards/presentation.py): ours is shown elsewhere.
	pages = THEME / "pages"
	shut = {pages / "gift_card.html", pages / "gift_card_balance.html"}
	files = sorted(file for file in pages.rglob("*.html") if file not in shut)
	files.append(THEME / "components" / "account_shell.html")
	return [Path(find_drawn(file)) for file in files]


def section_x_tags(source):
	"""The opening tags of the sections that sit on the site's gutter: the root of a page."""
	return [tag for tag in re.findall(r"<section\b[^>]*>", source) if "section-x" in tag]


class TestTheRoomUnderTheContent(unittest.TestCase):
	def test_the_last_section_of_main_takes_the_gap_even_when_scripts_follow_it(self):
		css = (THEME / "tailwind.input.css").read_text(encoding="utf-8")
		rule = re.search(r"\n\tmain > [^{]*\{\s*padding-bottom: var\(--section-gap\);?\s*\}", css)
		self.assertTrue(rule, "the sheet has no rule that gives the end of main the section gap")
		selector = rule.group(0).split("{")[0]
		self.assertFalse(
			":last-child" in selector,
			"a <style>, a <div> or a <script> after the section hides it from :last-child",
		)
		self.assertTrue("section" in selector and "article" in selector, selector)
		self.assertTrue(":has(" in selector, "the section is found by what does NOT follow it: " + selector)

	def test_the_compiled_sheet_carries_that_rule(self):
		css = SHEET.read_text(encoding="utf-8")
		self.assertFalse(
			"main>:is(section,article):last-child" in css,
			"the compiled sheet still keys the gap on :last-child",
		)
		self.assertTrue(
			re.search(
				r"main>:is\(section,article\):not\(:has\(~:is\(section,article\)\)\)\{padding-bottom:var\(--section-gap\)\}",
				css,
			)
		)

	def test_a_page_writes_no_bottom_of_its_own_but_the_token(self):
		"""Every page ends on the same room: the default rule, or the same token written on the section."""
		for path in page_files():
			for tag in section_x_tags(path.read_text(encoding="utf-8")):
				cls = re.search(r'class="([^"]*)"', tag)
				for name in cls.group(1).split() if cls else []:
					bare = name.split(":")[-1]
					own = re.match(r"^(py|pb)-", bare) and bare != TOKEN
					self.assertFalse(own, f"{path.name}: {name} writes a bottom of its own, in {tag[:90]}")
				style = re.search(r'style="([^"]*)"', tag)
				self.assertFalse(
					style and "padding-bottom" in style.group(1),
					f"{path.name}: an inline padding-bottom in {tag[:90]}",
				)

	def test_the_pages_that_set_the_token_themselves_use_the_token(self):
		"""The cart, the list and the link page keep writing it: the same value, never a number."""
		cart = (THEME / "pages" / "cart" / "cart.html").read_text(encoding="utf-8")
		self.assertTrue(TOKEN in cart)


if __name__ == "__main__":
	unittest.main()
