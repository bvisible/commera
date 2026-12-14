"""Bob's turns as Builder makes them, for tests of the tools Commera gives Bob."""

import importlib.util
import unittest


def builder_has_the_page_workspace() -> bool:
	try:
		return importlib.util.find_spec("builder.ai.agent.page.workspace") is not None
	except ModuleNotFoundError:
		return False


# //// Neoffice — Builder's develop branch has the page workspace these turns need; its v1.40.1 release has not.
needs_the_page_workspace = unittest.skipUnless(
	builder_has_the_page_workspace(), "Needs a Builder with builder.ai.agent.page, newer than v1.40.1"
)


def make_turn(page_id: str | None = None, root: dict | None = None, home: str = "dashboard"):
	"""A turn on the page's own home with `root` as its working tree, or a chat at `home` with no page."""
	from builder.ai.agent.loop import AgentRunner
	from builder.ai.agent.page.workspace import PageWorkspace
	from builder.ai.agent.tree import WorkingTree
	from builder.ai.session import page_home

	workspace = PageWorkspace(page_home(page_id) if page_id else home)
	if root is not None:
		workspace.tree = WorkingTree(root)
	turn = AgentRunner("", model="test-model", api_key="test-key", workspace=workspace)
	turn.unavailable_tools = turn.registry.unavailable(turn)
	return turn


def hold_edits(turn, page_id: str, root: dict) -> None:
	"""Edits to another page that wait for the user's OK, leaving it as `root`."""
	from builder.ai.agent.page_changes import OtherPageEdit
	from builder.ai.agent.tree import WorkingTree

	edit = OtherPageEdit(page_id)
	edit.tree = WorkingTree(root)
	turn.workspace.page_changes.edits[page_id] = edit


def offered(turn) -> set[str]:
	return {schema["function"]["name"] for schema in turn.registry.schemas(set(), turn.unavailable_tools)}
