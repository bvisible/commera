# //// Neoffice — added file (no upstream equivalent). The sheet to print and give (commera_loyalty/account.py).
import frappe

from commera.commera_loyalty.account import get_card_to_print
from commera.commera_loyalty.card_page import is_taken_at_till

no_cache = True


def get_context(context):
	asked = frappe.form_dict
	card = get_card_to_print(asked.get("card"), asked.get("signature"))
	if not card:
		raise frappe.DoesNotExistError
	context.no_cache = 1
	context.card = card
	context.at_till = is_taken_at_till()
	return context
