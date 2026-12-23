# //// Neoffice — added file (no upstream equivalent): what a page takes when a visitor opens one of the shop's forms.
from commera import guest_forms
from commera.api.storefront import rate_limited_guest_api


@rate_limited_guest_api("GET", limit=60, seconds=60)
def open_form(form: str) -> dict:
	return guest_forms.open_form(form)
