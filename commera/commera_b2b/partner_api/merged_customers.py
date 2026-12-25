# //// Neoffice — added file (no upstream equivalent). Two customers merged into one keep one access to the partner API.
"""`Commera Partner Access.customer` is unique, and Frappe's merge writes the customer who stays on both accesses. No access grows
unsaid. Nothing is deleted in before_rename: the desk plays it, rolls it back and leaves the merge to a job."""

import frappe
from frappe import _
from frappe.model.rename_doc import rename_doc
from frappe.utils import escape_html

from commera.commera_b2b.partner_api.access import ACTIVE, DOCTYPE


def set_access_aside(doc, method=None, old=None, new=None, merge=False) -> None:
	"""before_rename of a Customer: refuses, or takes the access of the one who goes out of the merge's way."""
	going = _access_of(old) if merge else None
	if not going:
		return
	names = [frappe.bold(escape_html(customer)) for customer in (old, new)]
	if going.status == ACTIVE and going.key_id:
		frappe.throw(
			_(
				"The key of {0} for the partner API is in use, and after the merge it would read the prices and the orders of {1}. Warn the person who uses it, suspend the access of {0}, then merge again."
			).format(*names),
			title=_("A partner API key is in use"),
		)
	if not _access_of(new):
		return
	frappe.db.set_value(DOCTYPE, going.name, "customer", None, update_modified=False)
	# Frappe hands `_local` over to the document after_rename receives
	doc._local = frappe._dict(getattr(doc, "_local", None) or {}, partner_access_aside=going.name)
	frappe.msgprint(
		_("{0} and {1} each had an access to the partner API: the access of {1} stays as it is.").format(
			*names
		)
	)


def join_accesses(doc, method=None, old=None, new=None, merge=False) -> None:
	"""after_rename of a Customer: the calls and the history of the access set aside join the one that stays."""
	kept = _access_of(new)
	aside = (getattr(doc, "_local", None) or {}).get("partner_access_aside") if merge else None
	if aside:
		_rename(aside, kept.name, merge=True)
	if kept and kept.name != new and not frappe.db.exists(DOCTYPE, new):
		_rename(kept.name, new)


def forget_buyer(doc, method=None) -> None:
	"""after_delete of a User: an access that names a deleted account can no longer be saved, nor suspended or opened again."""
	if not frappe.db.table_exists(DOCTYPE):
		return
	no_key = dict.fromkeys(("key_user", "key_id", "secret_hash", "key_created_on", "last_used_on"))
	frappe.db.set_value(DOCTYPE, {"key_user": doc.name}, no_key, update_modified=False)
	frappe.db.set_value(DOCTYPE, {"requested_by": doc.name}, "requested_by", None, update_modified=False)


def _access_of(customer: str):
	if not frappe.db.table_exists(DOCTYPE):
		return None
	fields = ["name", "status", "key_id"]
	return frappe.db.get_value(DOCTYPE, {"customer": customer}, fields, as_dict=True, for_update=True)


def _rename(old: str, new: str, merge: bool = False) -> None:
	# Whoever merges two customers has no right on their accesses, nor needs one
	rename_doc(
		DOCTYPE, old, new, merge=merge, ignore_permissions=True, show_alert=False, rebuild_search=False
	)
