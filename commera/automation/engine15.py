# //// Neoffice — added file (no upstream equivalent)
"""The names of Frappe's automation engine that `actions.py` uses, on Frappe 15, which has no engine: the actions are
Quest steps there (`quest_nodes.py`). What Frappe 16's engine lacks is upstream's `compat.py`."""

import frappe


class AutomationParamError(frappe.ValidationError):
	"""A step's setting is wrong; `fieldname` names the setting."""

	def __init__(self, message, fieldname=None):
		super().__init__(message)
		self.fieldname = fieldname


class AutomationAction:
	def permitted(self, doctype: str | None, user: str | None = None) -> bool:
		return True

	def check_permission(self, params: dict, doctype: str | None, user: str | None = None):
		pass


def render_context(doc, context: dict) -> dict:
	return {"doc": doc}


def render_value(value, doc, context: dict):
	"""Quest fills its own `{{ trigger.… }}` fields before the step runs. Nothing is rendered a second time: a shopper's
	name or review that holds template tags stays text."""
	return value
