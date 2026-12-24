# //// Neoffice — added file (no upstream equivalent)
"""Which engine runs the shop's automations: Quest wherever it is installed (24.12.2026), else Frappe 16's own.
Quest runs a flow with its publisher's rights; Frappe 16 runs it as Administrator, so only a System Manager writes one."""

import frappe

from commera.frappe15 import has_automation_engine

if has_automation_engine():
	from frappe.automation_engine.actions import base
else:
	from commera.automation import engine15 as base

AutomationParamError = base.AutomationParamError
render_context = base.render_context

QUEST_APP = "quest_automations"
# The context of a step that Quest runs (quest_nodes.py).
IN_QUEST = {"in_quest": True}


def quest_is_installed() -> bool:
	return QUEST_APP in frappe.get_installed_apps()


def quest_runs_the_shop() -> bool:
	return quest_is_installed() or not has_automation_engine()


class AutomationAction(base.AutomationAction):
	"""Frappe 17 asks every step whether its author may use it, and Commera's steps answer through `super()`. Frappe 16
	has neither method: without these two, Quest could not save a step that needs a right of its own."""

	def permitted(self, doctype: str | None, user: str | None = None) -> bool:
		asked = getattr(super(), "permitted", None)
		return asked(doctype, user) if asked else True

	def check_permission(self, params: dict, doctype: str | None, user: str | None = None):
		if asked := getattr(super(), "check_permission", None):
			asked(params, doctype, user)


def render_value(value, doc, context=None):
	"""Quest has filled its own `{{ trigger.… }}` fields in before the step runs. Nothing is rendered a second time there:
	a shopper's name or review that holds template tags stays text, it never runs on the server."""
	if (context or {}).get("in_quest"):
		return value
	return base.render_value(value, doc, context)
