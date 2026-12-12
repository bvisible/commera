__version__ = "1.0.0"

# //// Neoffice — Commera targets Frappe 16; this adds the names Frappe 15 lacks, before any other module loads.
# To remove when the fleet runs Frappe 16.
from commera import frappe15  # noqa: E402

frappe15.apply()
