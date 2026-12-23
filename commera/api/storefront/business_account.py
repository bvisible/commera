# //// Neoffice — added file (no upstream equivalent): a visitor asks for a business account, from b2b/request.html.
from commera.api.storefront import rate_limited_guest_api
from commera.b2b import account_request


# Counted on its own: the theme's method shares one count with the lookups of the form on Frappe 15 (frappe15.py).
@rate_limited_guest_api("POST", limit=20, seconds=60 * 60)
def send_request(
	company_name: str,
	first_name: str,
	last_name: str,
	email: str,
	address_line1: str = "",
	house_number: str = "",
	pincode: str = "",
	city: str = "",
	country: str = "",
	phone: str = "",
	tax_id: str = "",
	website: str = "",
	message: str = "",
	token: str = "",
	elapsed: str = "",
	captcha: str = "",
) -> None:
	account_request.send_request(
		{
			"company_name": company_name,
			"tax_id": tax_id,
			"website": website,
			"first_name": first_name,
			"last_name": last_name,
			"email": email,
			"phone": phone,
			"address_line1": address_line1,
			"house_number": house_number,
			"pincode": pincode,
			"city": city,
			"country": country,
			"message": message,
		},
		token=token,
		elapsed=elapsed,
		captcha=captcha,
	)
