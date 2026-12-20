# //// Neoffice — added file (no upstream equivalent): the shop's pages sit on the site's grid (2026-12-17).
# The header, the footer and the Builder's blocks sit on one container (`--container-width` and the gutters of
# builder/templates/includes/header_footer/theme_variables.html). The shop's pages had their own, full-width up to 96rem:
# a title at x=48 under a menu that started at x=184, a checkout whose columns were pushed to the two edges. They now read
# the same variables, and the checkout's two columns are separated by one gap.
import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
THEME = APP / "themes" / "commera_standard"
SHEET = APP / "public" / "themes" / "commera_standard" / "tailwind.output.css"


def section_x(css):
	return css[css.index("@utility section-x") :].split("\n}\n", 1)[0] if "@utility section-x" in css else css


class TestThePagesSitOnTheSiteGrid(unittest.TestCase):
	def test_the_gutter_of_a_page_reads_the_grid_of_the_builder(self):
		rule = section_x((THEME / "tailwind.input.css").read_text(encoding="utf-8"))
		self.assertIn("var(--container-width, 1280px)", rule)
		self.assertIn("var(--container-padding, 24px)", rule)
		self.assertIn("var(--container-padding-tablet, 16px)", rule)
		self.assertIn("var(--container-padding-phone, 16px)", rule)

	def test_the_shop_keeps_no_width_of_its_own(self):
		self.assertFalse(
			"--page-width" in (THEME / "tailwind.input.css").read_text(encoding="utf-8"), "input sheet"
		)
		self.assertFalse("--page-width" in SHEET.read_text(encoding="utf-8"), "compiled sheet")

	def test_the_compiled_sheet_carries_the_same_rule(self):
		"""The theme sheet is compiled by hand and committed: the rule must be in it, at the Builder's thresholds."""
		css = SHEET.read_text(encoding="utf-8")
		gutters = re.findall(
			# the build puts spaces around the "/" and after the comma; the rule is the same
			r"\.section-x\{padding-inline:calc\(max\(0px,\s*\(100% - var\(--container-width,1280px\)\)\s*/\s*2\) \+ var\((--container-padding[a-z-]*),(\d+px)\)\)\}",
			css,
		)
		self.assertEqual(
			[g[0] for g in gutters],
			["--container-padding-phone", "--container-padding-tablet", "--container-padding"],
		)
		self.assertIn("@media (min-width:577px){.section-x{", css)
		self.assertIn("@media (min-width:769px){.section-x{", css)


class TestTheCheckoutHasOneGap(unittest.TestCase):
	def test_the_two_columns_are_a_fluid_column_and_the_summary_with_one_gap(self):
		page = (THEME / "pages" / "cart" / "checkout.html").read_text(encoding="utf-8")
		self.assertFalse("minmax(0,40rem)" in page, "the form is capped")
		self.assertFalse("lg:justify-between lg:gap-12" in page, "the columns are pushed to the edges")
		self.assertEqual(page.count("lg:grid-cols-[minmax(0,1fr)_24rem] lg:items-start lg:gap-12"), 2)
