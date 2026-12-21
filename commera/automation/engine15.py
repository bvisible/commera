# //// Neoffice — added file (no upstream equivalent)
"""The names of Frappe's automation engine that `actions.py` uses and the running Frappe lacks: all of them on 15,
where the actions are Quest steps (`quest_nodes.py`); the last two, and the author's permissions, on a version-16 engine."""

import frappe
from frappe import _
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


class AuthorPermissions:
	"""Develop's rule for who may add a step, which a version-16 engine does not have yet: a step needs
	`required_permission` on the document it is given."""

	required_permission = "write"
	error = AutomationParamError

	def permitted(self, doctype: str | None, user: str | None = None) -> bool:
		if not self.requires_document:
			return False
		needed = self.required_permission
		return not (needed and doctype) or has_role_permission(doctype, needed, user)

	def check_permission(self, params: dict, doctype: str | None, user: str | None = None):
		if not self.requires_document:
			raise self.error(_("Only a System Manager can add this step"))
		needed = self.required_permission
		if needed and needed != "read" and not doctype:
			raise self.error(_("Pick a target whose Document Type is known"))
		if not self.permitted(doctype, user):
			raise self.error(_("You do not have {0} permission on {1}").format(_(needed), _(doctype)))


def with_author_permissions(engine_action, param_error):
	"""The engine's own action class, with the author's permissions it lacks and its own error for a refusal."""

	class AutomationAction(AuthorPermissions, engine_action):
		error = param_error

	return AutomationAction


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


def is_trusted_author(user: str | None = None) -> bool:
	return "System Manager" in frappe.get_roles(user)


def is_trusted_flow(rule) -> bool:
	"""Develop's rule: the `frappe` helpers skip permission checks, so a template gets them only in a flow that a
	System Manager both created and last saved."""
	return bool(rule and rule.get("owner") and rule.get("modified_by")) and (
		is_trusted_author(rule.get("owner")) and is_trusted_author(rule.get("modified_by"))
	)


def render_flow_template(template: str, values: dict, rule=None) -> str:
	"""A named flow that is not trusted gets no template: develop gives it plain data, which is not ported here.
	A Quest step names no flow: its Email Template is written by a System Manager or the shop's Admin."""
	if rule is not None and not is_trusted_flow(rule):
		frappe.throw(
			_("Only a flow saved by a System Manager can use a template."), title=_("Template Error")
		)
	return frappe.render_template(template, values)
