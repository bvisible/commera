# //// Neoffice — added folder (no upstream equivalent): what keeps a shopper coming back, behind one key.
import frappe


def is_active() -> bool:
	conf = getattr(frappe.local, "conf", None)
	return bool(conf and conf.get("commera_loyalty_active"))
