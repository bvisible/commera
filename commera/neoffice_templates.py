# //// Neoffice — added file (no upstream equivalent)
"""What the loaders of Commera's templates change on the way, so that upstream's own templates stay as upstream writes them."""

import re

from jinja2 import BaseLoader

# Other apps import this name without saying whose it is (our `suite` does, in Frappe's sign-in e-mails), and Frappe looks
# in the last installed app first. Commera's own e-mails say "commera/templates/emails/macros.html".
# The two carousels are the webshop's own, which its product page includes by that name; a page that asks for ours says
# "commera/templates/includes/…" (`website_components` in neoffice_hooks.py).
NAMES_OF_OTHER_APPS = frozenset(
	{
		"templates/emails/macros.html",
		"templates/includes/product_carousel.html",
		"templates/includes/brand_carousel.html",
	}
)

# Our web servers answer 403 to every URL that holds `/vendor/`, the folder upstream serves Alpine, Embla and Chart.js from:
# no page of the shop had its interactions. A page asks for `lib`, a link to that same folder.
# To remove, links included, once no server has that rule.
VENDOR_FOLDER = re.compile(r"(/assets/commera/js|\bscripts)/vendor/")


def ask_for_lib(source: str) -> str:
	return VENDOR_FOLDER.sub(r"\1/lib/", source) if "/vendor/" in source else source


class OwnTemplates(BaseLoader):
	"""Commera's templates, as they are served."""

	def __init__(self, loader):
		self.loader = loader

	def get_source(self, environment, template):
		source, path, is_current = self.loader.get_source(environment, template)
		return ask_for_lib(source), path, is_current

	def list_templates(self):
		return self.loader.list_templates()
