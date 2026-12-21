# //// Neoffice — added file (no upstream equivalent)
"""The names of Frappe's automation engine that `actions.py` uses and the running Frappe lacks: all of them on 15,
where the actions are Quest steps (`quest_nodes.py`); the last two on a version-16 engine."""

import frappe
from frappe.permissions import get_role_permissions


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


def has_role_permission(doctype: str, ptype: str, user: str | None = None) -> bool:
	"""Role permission only, as Frappe's: a document shared with the user does not count for the doctype."""
	perms = get_role_permissions(frappe.get_meta(doctype), user=user, is_owner=True)
	return bool(perms.get(ptype) or perms.get("if_owner", {}).get(ptype))


def render_context(doc, context: dict) -> dict:
	return {"doc": doc}


def render_value(value, doc, context: dict):
	"""Quest fills its own `{{ trigger.… }}` fields before the step runs. Nothing is rendered a second time: a shopper's
	name or review that holds template tags stays text."""
	return value


def render_flow_template(template: str, values: dict, rule=None) -> str:
	# An Email Template is rendered by the renderer every email template sent from Frappe 15 uses.
	return frappe.render_template(template, values)
