# //// Neoffice — added file (no upstream equivalent)
"""The hooks of the shop and of neoffice_theme run in the order the two were installed, which no instance chose."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe

EITHER = ("commera", "neoffice_theme")


@contextmanager
def runs_first(app: str):
	hooks = {
		doctype: {
			event: sorted(handlers, key=lambda path: not path.startswith(f"{app}."))
			for event, handlers in events.items()
		}
		for doctype, events in frappe.get_doc_hooks().items()
	}
	with patch.object(frappe, "get_doc_hooks", return_value=hooks):
		yield
