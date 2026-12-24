# //// Neoffice — added file (no upstream equivalent)
"""The names of Frappe's automation engine that `engine.py` hands to the shop's steps, on Frappe 15, which has no engine:
they only run in Quest there (`quest_nodes.py`). What Frappe 16's engine lacks is upstream's `compat.py`."""

import frappe


class AutomationParamError(frappe.ValidationError):
	"""A step's setting is wrong; `fieldname` names the setting."""

	def __init__(self, message, fieldname=None):
		super().__init__(message)
		self.fieldname = fieldname


class AutomationAction:
	pass


def render_context(doc, context: dict) -> dict:
	return {"doc": doc}


def render_value(value, doc, context: dict):
	return value
