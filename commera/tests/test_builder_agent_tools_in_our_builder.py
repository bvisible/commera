# //// Neoffice — added file (no upstream equivalent): Bob's two Commera tools in the Builder fork we run.
"""Builder's develop branch keeps the page a turn works on on `turn.workspace`; our fork (v1.40.1) keeps it on the turn
itself (`page_id`, `tree`, `page_changes`). Commera's tools read the first and were never offered by the second, even
once the fork read the `builder_agent_tools` hook. These tests run Bob's turn as the fork makes it."""

import importlib
import unittest

import frappe
from frappe.tests import IntegrationTestCase

from commera.builder_themes.agent_tools import CHECK_PAGE, GET_BLOCK
from commera.builder_themes.pages import HOME, PRODUCT_DETAIL, get_theme_pages, is_builder_installed
from commera.builder_themes.theme import create_builder_theme
from commera.tests.builder_turns import builder_has_the_page_workspace
from commera.tests.test_builder_theme_checks import block, product_page

THEME = "Test Fork Agent Theme"


def our_builder_reads_the_hook() -> bool:
	try:
		return hasattr(importlib.import_module("builder.ai.agent.registry"), "hook_tools")
	except ImportError:
		return False


needs_our_builder = unittest.skipUnless(
	our_builder_reads_the_hook() and not builder_has_the_page_workspace(),
	"Needs the Builder fork that reads builder_agent_tools and keeps the turn's page on the turn itself",
)


def make_turn(page_id: str | None = None, root: dict | None = None):
	"""Bob's turn on `page_id`, with `root` as its working tree, as the fork builds it."""
	from builder.ai.agent.loop import AgentRunner
	from builder.ai.agent.tree import WorkingTree

	turn = AgentRunner("", model="test-model", api_key="test-key", page_id=page_id)
	if root is not None:
		turn.tree = WorkingTree(root)
	turn.unavailable_tools = turn.registry.unavailable(turn)
	return turn


def offered(turn) -> set[str]:
	return {schema["function"]["name"] for schema in turn.registry.schemas(set(), turn.unavailable_tools)}


@unittest.skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
@needs_our_builder
class TestBobTurnsInOurBuilder(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		create_builder_theme(THEME)
		self.pages = get_theme_pages(THEME)

	def tool(self, name):
		from builder.ai.agent.registry import build_default_registry

		return build_default_registry().get(name)

	def test_bob_is_offered_both_tools_on_a_theme_page_and_only_there(self):
		on_a_theme_page = offered(make_turn(self.pages[HOME]))
		other = frappe.get_doc({"doctype": "Builder Page", "page_title": "Not a theme page"}).insert()

		self.assertTrue({CHECK_PAGE, GET_BLOCK} <= on_a_theme_page)
		self.assertFalse({CHECK_PAGE, GET_BLOCK} & offered(make_turn(other.name)))
		self.assertFalse({CHECK_PAGE, GET_BLOCK} & offered(make_turn()))

	def test_bob_calls_the_check_through_the_turn(self):
		page = self.pages[PRODUCT_DETAIL]
		frappe.db.set_value("Builder Page", page, "draft_blocks", frappe.as_json([product_page()]))
		turn = make_turn(page, product_page())

		reply = turn.run_op({"tool_name": CHECK_PAGE, "args": {}}, {})

		self.assertEqual(reply, "OK: the Product Detail page passes Commera's checks.")

	def test_the_check_reads_this_turns_edits_not_the_saved_page(self):
		page = self.pages[PRODUCT_DETAIL]
		frappe.db.set_value("Builder Page", page, "draft_blocks", frappe.as_json([product_page()]))
		wrong = block("p", bind={"innerHTML": "commera.product.titel"})
		turn = make_turn(page, product_page(wrong))

		reply = self.tool(CHECK_PAGE).handler(turn, {})

		self.assertTrue(reply.startswith("FAILED: 1 to fix on the Product Detail page"), reply)
		self.assertIn("commera.product.titel", reply)

	def test_the_check_reads_the_edits_held_for_another_theme_page(self):
		from builder.ai.agent.page_changes import OtherPageEdit
		from builder.ai.agent.tree import WorkingTree

		other = self.pages[PRODUCT_DETAIL]
		frappe.db.set_value("Builder Page", other, "draft_blocks", frappe.as_json([product_page()]))
		wrong = block("p", bind={"innerHTML": "commera.product.titel"})
		turn = make_turn(self.pages[HOME], block("div"))
		edit = OtherPageEdit(other)
		edit.tree = WorkingTree(product_page(wrong))
		turn.page_changes.edits[other] = edit

		reply = self.tool(CHECK_PAGE).handler(turn, {"page": other})

		self.assertTrue(reply.startswith("FAILED: 1 to fix on the Product Detail page"), reply)

	def test_the_blocks_come_with_the_pages_own_sections(self):
		turn = make_turn(self.pages[HOME], block("div"))

		reply = self.tool(GET_BLOCK).handler(turn, {})

		self.assertIn("data-commera-", reply)
		self.assertNotIn("FAILED", reply)

	def test_a_turn_off_the_page_is_told_there_is_no_page_to_check(self):
		reply = self.tool(CHECK_PAGE).handler(make_turn(), {})

		self.assertTrue(reply.startswith("FAILED: "), reply)
