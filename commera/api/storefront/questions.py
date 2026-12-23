# //// Neoffice — added file (no upstream equivalent): a question about a product, asked from its page.
from commera import product_questions
from commera.api.storefront import rate_limited_guest_api


@rate_limited_guest_api("POST", limit=20, seconds=60 * 60)
def ask(
	product: str,
	question: str,
	full_name: str,
	email: str,
	phone: str = "",
	item_code: str = "",
	token: str = "",
	elapsed: str = "",
	captcha: str = "",
) -> None:
	product_questions.ask(
		product,
		question=question,
		full_name=full_name,
		email=email,
		phone=phone,
		item_code=item_code,
		token=token,
		elapsed=elapsed,
		captcha=captcha,
	)
