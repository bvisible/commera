# //// Neoffice — added file (no upstream equivalent). The merchant's settings of the loyalty points.
"""Read and written through Commera Loyalty Settings: who may change them may change the program behind them
(commera_loyalty/program.py), which ERPNext opens to its own accountants only."""

import frappe

from commera.api.admin.shops import read_json
from commera.commera_loyalty import program
from commera.commera_loyalty.points import SETTINGS


@frappe.whitelist()
def get_loyalty_settings() -> dict:
	frappe.has_permission(SETTINGS, ptype="read", throw=True)
	return program.get_settings()


@frappe.whitelist(methods=["POST"])
def save_loyalty_settings(values: dict | str) -> dict:
	frappe.has_permission(SETTINGS, ptype="write", throw=True)
	return program.save_settings(read_json(values, dict))


@frappe.whitelist()
def preview_loyalty_gauge(levels: list | str) -> dict | None:
	frappe.has_permission(SETTINGS, ptype="read", throw=True)
	return program.preview_gauge(read_json(levels, list))
