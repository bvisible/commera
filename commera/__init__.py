__version__ = "16.0.0-rc.2"

# //// Neoffice — Commera targets Frappe 16; this adds the names Frappe 15 lacks, before any other module loads.
# To remove when the fleet runs Frappe 16.
from commera import frappe15

frappe15.apply()

# //// Neoffice — Commera sleeps on a site until its site_config says `commera_active`; see dormant.py.
from commera import dormant

dormant.install()
