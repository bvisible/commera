from commera.plugin_events import on_payment_entry_submit
from commera.refunds import note_sales_order, refund_for_entry  # //// Neoffice


# //// Neoffice — the provider is asked before the entry is submitted: its refusal leaves the entry a draft, where
# //// upstream asked after the books were written and its call committed them (commera/refunds.py).
def before_submit(doc, method=None):
	note_sales_order(doc)
	refund_for_entry(doc)


def on_submit(doc, method=None):
	on_payment_entry_submit(doc)  # //// Neoffice — the refund moved to before_submit
