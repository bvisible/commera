# //// Neoffice — added file (no upstream equivalent)
"""What the loaders of Commera's templates change on the way, so that upstream's own templates stay as upstream writes them."""

# Other apps import this name without saying whose it is (our `suite` does, in Frappe's sign-in e-mails), and Frappe looks
# in the last installed app first. Commera's own e-mails say "commera/templates/emails/macros.html".
NAMES_OF_OTHER_APPS = frozenset({"templates/emails/macros.html"})
