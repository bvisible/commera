# //// Neoffice — added file (no upstream equivalent): bwhtech/commera#837 (open upstream) adds a CommeraWorkspace written
# //// for Builder's earlier contract (`get_guide(page_id)`, which Builder no longer calls). This one follows the final
# //// contract: a static `guide` and `get_page_context(page_id)`. To remove when upstream merges a workspace of its own.
"""What Commera gives Bob, Builder's agent, through the builder_agent_workspace hook."""

# Builder imports this module only when it is installed and supports workspaces.
from builder.ai.agent.page.workspace import PageWorkspace

from commera.builder_themes.agent_context import GUIDE, get_agent_context
from commera.builder_themes.agent_tools import get_tools


class CommeraWorkspace(PageWorkspace):
	"""Subclasses PageWorkspace so Commera's plugin home stays valid if Bob opens there."""

	# In Bob's system prompt, which the provider caches: no site data, nothing that depends on the page.
	guide = GUIDE

	@classmethod
	def get_tools(cls) -> list:
		return get_tools()

	@classmethod
	def get_page_context(cls, page_id: str) -> str | None:
		"""The theme text for a page of a Commera theme (keys, a sample of its data, rules); None for any other page."""
		return get_agent_context(page_id)
