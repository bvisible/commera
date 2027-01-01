# //// Neoffice — added file (no upstream equivalent)
from frappe.model.document import Document


class CommeraTakeoverJournal(Document):
	"""One record a site, written and read by commera/webshop_catalog/migration.py (get_journal, save_journal)."""
