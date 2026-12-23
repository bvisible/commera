# //// Neoffice — added file (no upstream equivalent)
"""The forms of the shop a visitor may send share the guard of the site's messages, which lives in the Neoffice theme.
The CI has no theme: a stand-in module takes the place of `neoffice_theme.website_messages`."""

import importlib
import sys
import types
from contextlib import contextmanager, suppress
from unittest.mock import Mock, patch

import frappe
from frappe.tests import UnitTestCase

from commera import guest_forms
from commera.api.storefront.guest_forms import open_form
from commera.guest_forms import QUESTION, QUOTE


@contextmanager
def theme_with(**functions):
	"""The theme is there, and its site's messages answer with `functions`."""
	module = types.ModuleType("neoffice_theme.website_messages")
	with suppress(ImportError):  # where the theme is, its own hooks call the rest of this module
		module.__dict__.update(vars(importlib.import_module(module.__name__)))
	module.SHOP_LIMITS = {"address_hour": (5, 3600)}
	for name, function in functions.items():
		setattr(module, name, function)
	package = sys.modules.get("neoffice_theme") or types.ModuleType("neoffice_theme")
	stand_ins = {"neoffice_theme": package, module.__name__: module}
	real = {name: sys.modules.get(name) for name in stand_ins}
	sys.modules.update(stand_ins)
	try:
		with patch("commera.guest_forms.theme_installed", return_value=True):
			yield module
	finally:
		# Not patch.dict: it also drops what was first imported meanwhile, and the next import makes the classes twice.
		for name, was in real.items():
			if was is None:
				sys.modules.pop(name, None)
			else:
				sys.modules[name] = was


class TestTheFormsOfAVisitor(UnitTestCase):
	def test_a_page_takes_its_token_for_the_form_it_opens(self):
		opened = {"token": "T1", "decoy": "f12", "turnstile_site_key": ""}
		with theme_with(open_guest_form=Mock(return_value=opened)) as theme, self.set_user("Guest"):
			self.assertEqual(open_form(QUESTION), opened)
			theme.open_guest_form.assert_called_once_with(QUESTION)

	def test_a_form_the_shop_does_not_have_opens_nothing(self):
		with theme_with(open_guest_form=Mock()) as theme:
			for name in ("", "contact", "webform:x"):
				with self.subTest(name=name), self.assertRaises(frappe.DoesNotExistError):
					guest_forms.open_form(name)
			theme.open_guest_form.assert_not_called()

	def test_without_the_theme_no_form_is_offered(self):
		with patch("commera.guest_forms.theme_installed", return_value=False):
			self.assertFalse(guest_forms.are_offered())
			self.assertRaises(frappe.DoesNotExistError, guest_forms.open_form, QUESTION)

	def test_the_proof_of_the_page_reaches_the_guard_under_the_shops_own_limits(self):
		seen = frappe._dict(repeated=False, reasons=[])
		with theme_with(check_guest_form=Mock(return_value=seen)) as theme:
			answer = guest_forms.check(
				QUOTE,
				text="Twenty",
				email="a@example.com",
				about="ITEM",
				token="T1",
				elapsed=None,
				captcha="c",
			)
			self.assertIs(answer, seen)
			(form,), sent = theme.check_guest_form.call_args
		self.assertEqual(form, QUOTE)
		self.assertEqual(sent["limits"], theme.SHOP_LIMITS)
		# None would tell the guard that this form does not count the typing time: every form of the shop does.
		self.assertEqual((sent["address"], sent["token"], sent["elapsed"]), ("a@example.com", "T1", ""))

	def test_a_doubtful_sending_is_held_with_its_reasons(self):
		with theme_with(hold_guest_form=Mock()) as theme:
			guest_forms.hold(["token missing"], subject="A quote", text="Twenty", email="a@example.com")
			(reasons,), kept = theme.hold_guest_form.call_args
		self.assertEqual(
			(reasons, kept["subject"], kept["address"]), (["token missing"], "A quote", "a@example.com")
		)
