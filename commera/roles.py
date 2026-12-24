import frappe
from frappe.apps import DESK_APP_PATTERN
from frappe.core.doctype.doctype.doctype import clear_permissions_cache, validate_permissions_for_doctype
from frappe.permissions import reset_perms, setup_custom_perms

COMMERA_ADMIN = "Commera Admin"
COMMERA_USER = "Commera User"
# //// Neoffice — who runs the shop. Upstream reserves publishing, the store setup and several writes to the System
# //// Manager, a role no client holds: the shop's own admin does them (21.12.2026).
SHOP_OWNER_ROLES = ("System Manager", COMMERA_ADMIN)
AUTOMATION_DOCTYPES = (
	"Automation Flow",
	"Automation Run",
)  # //// Neoffice — Frappe 16 doctypes, see add_commera_roles

# A Custom DocPerm row replaces all of a doctype's own DocPerm rows, so Commera's own doctypes grant
# Commera Admin in their doctype JSON instead.
ADMIN_PERMISSIONS = {
	"Item": ("read", "write", "create", "delete"),
	"Item Group": ("read", "write", "create"),
	"Item Attribute": ("read", "write", "create"),
	"Item Price": ("read", "write", "create"),
	# //// Neoffice — the shop's discounts are the ERP's records (discounts/records.py). Their codes are Coupon Codes, and
	# //// so is a gift card: no right on them, not even select. The Discounts and Gift cards screens write them, each with
	# //// its own check; the standard API would give the codes, their uses and their balance.
	"Pricing Rule": ("read", "write", "create", "delete"),
	"Address": ("read",),
	"Brand": ("read",),
	"Customer": ("read", "write"),
	"Customer Group": ("read",),
	"Email Template": ("read",),
	"Quotation": ("read", "write", "create", "submit", "cancel", "amend"),
	"Sales Order": ("read", "write", "submit"),
	"Delivery Note": ("read", "write", "create", "submit", "cancel", "delete"),
	# //// Neoffice — the shop's owner has Nora draft a sales invoice and a supplier order (restocking) from the dashboard,
	# //// as himself: he holds no Accounts User or Purchase User. Create, write and delete: the card's "Undo" throws a draft
	# //// away, and a validated document cannot be deleted (it must be cancelled first, which he cannot). Nothing is validated
	# //// or cancelled. A shop installed before gets the rights from the patches grant_commera_admin_supplier_order_and_invoice_drafts
	# //// (read, write, create) and grant_commera_admin_supplier_order_and_invoice_delete (delete).
	"Sales Invoice": ("read", "write", "create", "delete"),
	"Purchase Order": ("read", "write", "create", "delete"),
	# //// Neoffice — ERPNext checks, as the shop's owner, what a draft reads while it is filled: the buying tax template of a
	# //// supplier order and the customer's receivable account of an invoice made from an order. Select only: he picks
	# //// them, never writes them. Without them Nora's draft is refused with "Not permitted" (measured 20.12.2026).
	"Purchase Taxes and Charges Template": ("select",),
	"Account": ("select",),
	"Payment Entry": ("read",),
	"Stock Entry": ("read", "write", "create", "submit"),
	# //// Neoffice — ERPNext writes it as the shop's owner when a used unit comes in, or goes out, with its serial number
	"Serial and Batch Bundle": ("read", "write", "create", "submit"),
	"Stock Ledger Entry": ("read",),
	"Warehouse": ("read",),
	# //// Neoffice — stock bought from a supplier is received on a Purchase Receipt, from the Add stock window.
	"Supplier": ("read",),
	"Purchase Receipt": ("read", "write", "create", "submit"),
	# //// Neoffice — the doctype JSON grants Desk User, not All: a portal customer does not read the settings.
	# //// Commera Admin writes them too: the dashboard saves them as the shop's owner, who is no Website Manager.
	"Commera Settings": ("read", "write"),
	# //// Neoffice — the Options window saves a colour as the seller, who is no System Manager. A site that holds
	# //// Custom DocPerm rows for Swatch ignores the doctype JSON, so the grant is made here, like Commera Settings'.
	"Swatch": ("read", "write", "create", "delete"),
	# //// Neoffice — a Quest workflow starts from a store event only if its publisher reads the event; a site with Custom
	# //// DocPerm rows for Commera Event ignores the doctype JSON, so the grant is made here.
	"Commera Event": ("read",),
	"Automation Flow": ("read", "write", "create", "delete"),
	"Automation Run": ("read",),
}


def add_commera_roles():
	for role in (COMMERA_ADMIN, COMMERA_USER):
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True
			)

	for doctype, permission_types in ADMIN_PERMISSIONS.items():
		# //// Neoffice — Frappe 15 has no automation engine, so no Automation Flow or Automation Run to grant.
		if doctype in AUTOMATION_DOCTYPES and not frappe.db.exists("DocType", doctype):
			continue
		add_admin_permission(doctype, permission_types)
	# //// Neoffice — every product has a Website Item and the webshop saves it with the Item, so who manages
	# //// products manages it too. Only where the webshop app is installed.
	if frappe.db.exists("DocType", "Website Item"):
		add_admin_permission("Website Item", ADMIN_PERMISSIONS["Item"])


def add_admin_permission(doctype: str, permission_types: tuple[str, ...]):
	setup_custom_perms(doctype)
	if frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": COMMERA_ADMIN, "permlevel": 0}):
		return

	frappe.get_doc(
		{
			"doctype": "Custom DocPerm",
			"parent": doctype,
			"parenttype": "DocType",
			"parentfield": "permissions",
			"role": COMMERA_ADMIN,
			"permlevel": 0,
			# //// Neoffice — Frappe gives a new row "read" by default: a doctype the role only selects (the account and the
			# //// buying tax template a draft is filled with) must stay unreadable, so every right is set, "read" included.
			"read": 0,
			**dict.fromkeys(permission_types, 1),
		}
	).insert(ignore_permissions=True)
	validate_permissions_for_doctype(doctype)


def remove_commera_permissions():
	"""Uninstall: drop Commera's Custom DocPerm rows. A doctype left with an exact copy of its own
	rules goes back to them, so a merchant's changes stay."""
	from commera.patches.drop_commera_custom_docperms import get_rules

	roles = (COMMERA_ADMIN, COMMERA_USER)
	doctypes = frappe.get_all(
		"Custom DocPerm", filters={"role": ("in", roles)}, pluck="parent", distinct=True
	)
	frappe.db.delete("Custom DocPerm", {"role": ("in", roles)})
	for doctype in doctypes:
		if get_rules("Custom DocPerm", doctype) == get_rules("DocPerm", doctype):
			reset_perms(doctype)
		clear_permissions_cache(doctype)


def has_app_permission(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if frappe.get_cached_value("User", user, "user_type") != "System User":
		return False
	return bool({COMMERA_ADMIN, COMMERA_USER, "System Manager"} & set(frappe.get_roles(user)))


def is_commera_admin(user: str | None = None) -> bool:
	return bool({COMMERA_ADMIN, "System Manager"} & set(frappe.get_roles(user)))


def require_theme_creator():
	# //// Neoffice — the shop's admin holds no right to write a Shop Theme: over the API that right also builds a
	# //// DocType and moves theme folders. It creates its themes through the two actions that ask this.
	if COMMERA_ADMIN not in frappe.get_roles():
		frappe.has_permission("Shop Theme", ptype="create", throw=True)


def require_theme_deleter():
	# //// Neoffice — as require_theme_creator: the shop's admin deletes the themes it made through delete_theme,
	# //// which holds the rule (never the live one, never one an app ships), and has no Shop Theme delete right.
	if COMMERA_ADMIN not in frappe.get_roles():
		frappe.has_permission("Shop Theme", ptype="delete", throw=True)


def is_commera_user_only(user: str | None = None) -> bool:
	roles = set(frappe.get_roles(user))
	return COMMERA_USER in roles and not {COMMERA_ADMIN, "System Manager"} & roles


def save_commera_default_app(login_manager):
	user = login_manager.user
	if is_commera_user_only(user) and frappe.db.get_value("User", user, "default_app") != "commera":
		frappe.db.set_value("User", user, "default_app", "commera")


def redirect_commera_users_from_desk(context):
	request = getattr(frappe.local, "request", None)
	if request and DESK_APP_PATTERN.match(request.path) and is_commera_user_only():
		frappe.redirect("/commera")
