import frappe
from frappe.permissions import AUTOMATIC_ROLES

from commera import neo_plugin_events  # //// Neoffice

PLUGINS_USER = "commera-plugins@commera.local"
# ERPNext strips employee roles from users with no linked Employee, which would re-save on every run.
EXCLUDED_PLUGIN_ROLES = (*AUTOMATIC_ROLES, "Administrator", "Employee", "Employee Self Service")


def add_plugin_user(setup_args=None):
	# Frappe counts any System User as its setup wizard done, then skips the country slide and ERPNext fails.
	if not frappe.is_setup_complete():
		return
	neo_plugin_events.tidy_plugin_user()  # //// Neoffice — its mark, the roles it may not hold, those the site lost

	desk_roles = frappe.get_all(
		"Role",
		# //// Neoffice — WITHHELD_ROLES: upstream gives the account every desk role
		filters={
			"desk_access": 1,
			"disabled": 0,
			"name": ["not in", (*EXCLUDED_PLUGIN_ROLES, *neo_plugin_events.WITHHELD_ROLES)],
		},
		pluck="name",
	)
	if not frappe.db.exists("User", PLUGINS_USER):
		user = frappe.new_doc("User")
		user.update(
			{
				"email": PLUGINS_USER,
				"first_name": "Commera Plugins",
				"user_type": "System User",
				"enabled": 1,
				"send_welcome_email": 0,
				**neo_plugin_events.get_service_mark(),  # //// Neoffice — the account is no person
			}
		)
		user.append_roles(*desk_roles)
		user.insert(ignore_permissions=True, set_name=PLUGINS_USER)
		return

	existing_roles = frappe.get_all(
		"Has Role", filters={"parent": PLUGINS_USER, "parenttype": "User"}, pluck="role"
	)
	missing_roles = set(desk_roles) - set(existing_roles)
	if missing_roles:
		user = frappe.get_doc("User", PLUGINS_USER)
		# Setup and migrate hooks can run under the store owner without full User write rights.
		user.flags.ignore_permissions = True
		user.add_roles(*missing_roles)
