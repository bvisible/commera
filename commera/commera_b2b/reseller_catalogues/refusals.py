# //// Neoffice — added file (no upstream equivalent). Why something was refused to a reseller, in words.
"""A refusal is a code where it is decided, and a sentence where a person reads it: the job that makes a catalogue keeps the
code, and its owner reads the sentence in the language of the page."""

import frappe
from frappe import _


class Refused(Exception):
	"""`code` is a key of say(); `number` the limit the sentence names; `field` the box of the page it is about."""

	def __init__(self, code: str, number: int | None = None, field: str | None = None):
		super().__init__(code)
		self.code, self.number, self.field = code, number, field


def name_field(field: str | None) -> str:
	return {
		"brand_name": _("Name of your brand"),
		"contact_email": _("Email"),
		"contact_phone": _("Phone"),
		"contact_website": _("Website"),
		"contact_address": _("Address"),
		"vat_number": _("VAT number"),
		"footer_text": _("At the foot of each page"),
		"primary_colour": _("Main colour"),
		"secondary_colour": _("Second colour"),
	}.get(field or "", field or "")


def say(code: str, number: int | None = None, field: str | None = None) -> str:
	sentences = {
		# the brand
		"required": _("{0}: this box is empty."),
		"too_long": _("{0}: too long."),
		"unprintable": _("{0}: some characters cannot be printed."),
		"bad_colour": _("{0}: write it like #1F4A3A."),
		"bad_email_field": _("{0}: write one address, like name@example.com."),
		"bad_website": _("{0}: write it like www.example.com."),
		"logo_too_large": _("This logo is too large: 2 MB at most."),
		"logo_not_an_image": _("This file cannot be read as a picture. Send a PNG or a JPEG."),
		"logo_format": _("The logo must be a PNG or a JPEG."),
		"logo_too_many_pixels": _("This picture is too big. Send a smaller one."),
		# the margins
		"bad_percent": _("A margin is a number between 0 and 300."),
		"bad_rounding": _("Choose the rounding from the list."),
		"too_many_margins": _("You have too many margins of their own: {0} at most."),
		"twice": _("Two margins are for the same product, category or brand."),
		"unknown_target": _("One of the margins is for something the shop no longer sells. Remove it."),
		# what a catalogue holds
		"nothing_chosen": _("Choose at least one category, one brand or one product."),
		"too_many_choices": _(
			"Your choice has too many entries. Take categories rather than products one by one."
		),
		"unreadable": _("Your choice could not be read. Reload the page."),
		"empty": _("This choice no longer holds any product."),
		"too_many_products": _("This choice holds more than {0} products. Make it smaller."),
		"too_many_lines": _("This file would hold more than {0} lines. Make your choice smaller."),
		"too_many_pages": _("This catalogue would run to more than {0} pages. Make your choice smaller."),
		"too_heavy": _("This catalogue would be too heavy. Take lighter pictures, or fewer products."),
		"no_title": _("Give it a name."),
		"title_too_long": _("The name is too long: {0} characters at most."),
		"title_not_plain": _("The name cannot hold the signs less than and greater than."),
		"bad_option": _("Reload the page: one of the choices is no longer offered."),
		# making it
		"no_brand": _("Save your brand first."),
		"no_margins": _("Save your margins first."),
		"busy": _("A catalogue is still being made. Wait for it to finish."),
		"daily_limit": _("You made {0} catalogues in 24 hours, the most there can be. Try again later."),
		"no_engine": _("This shop cannot make PDF files at the moment."),
		"closed": _("The shop closed your access to catalogues."),
		"failed": _("It could not be made. Try again, and write to the shop if it stops once more."),
		"too_fast": _("Wait a moment, then try again."),
		"stalled": _("It took too long and was stopped. Try again with fewer products."),
		# sharing it
		"not_ready": _("This catalogue is not finished yet."),
		"holds_costs": _("This file holds what you pay: it never gets a link."),
		"bad_days": _("Choose how long the link stays open from the list."),
		"no_link": _("This catalogue has no open link."),
		"bad_email": _("Write one email address."),
		"message_too_long": _("Your message is too long: {0} characters at most."),
		"message_with_link": _("Your message cannot hold a web address: the button opens your catalogue."),
		"mail_limit": _("You sent {0} emails in 24 hours, the most there can be. Try again later."),
		"mail_limit_to": _("You already wrote to this address {0} times in 24 hours."),
		"mail_failed": _("The email could not be sent. Copy the link and send it yourself."),
		# the feeds
		"too_many_feeds": _("You have {0} feeds, the most there can be. Stop one to make another."),
		"feed_busy": _("This feed is being refreshed. Wait a moment."),
		"refresh_limit": _("This feed was refreshed {0} times in 24 hours. Try again later."),
	}
	sentence = sentences.get(code) or _("This could not be done.")
	return sentence.format(name_field(field) if field else number)


def throw(refusal: Refused) -> None:
	frappe.throw(say(refusal.code, refusal.number, refusal.field))
