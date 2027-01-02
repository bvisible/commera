# //// Neoffice — added file (no upstream equivalent)
"""What the shop of ours tells beside upstream's types: the types of our own, and the fields we add to theirs. types.py takes
them as bases, so that its text stays upstream's."""

from typing import Literal, NotRequired, TypedDict


# the shopper's loyalty points (commera_loyalty)
class LoyaltyState(TypedDict):
	# Absent for a visitor who has no balance here.
	points: NotRequired[int]
	usable: NotRequired[int]
	factor: NotRequired[float]
	value: NotRequired[float]
	program: NotRequired[str]
	used: NotRequired[int]
	used_value: NotRequired[float]
	# the same two counts as a page writes them.
	number: NotRequired[str]
	used_number: NotRequired[str]
	left_text: NotRequired[str]
	# the points this cart earns, and the gauge of the signed-in buyer.
	earn: dict | None
	standing: NotRequired[dict | None]


class ProductPromotion(TypedDict):
	# the fewest pieces that give a discount through an ERPNext Pricing Rule: 0 for one piece.
	min_qty: int
	text: str


class StockLine(TypedDict):
	# what the shop says of the stock: "In stock", "Only 3 pieces left", "On order, 10 days".
	text: str
	tone: Literal["green", "amber", "gray"]


class CategoryFacet(TypedDict):
	# a category with the products a visitor finds in it, and the categories below it.
	value: str
	label: str
	count: int
	children: list["CategoryFacet"]


# the whole class: one of the stocks a product is sold from, the store or a supplier's
class StockSource(TypedDict):
	warehouse: str
	label: str
	# None when the item is sold without stock tracking or beyond its stock.
	quantity_available: float | None
	available: bool
	# None when the source states no delay.
	delivery_days: int | None
	# Ready to show, in the request language; "" when there is nothing to say.
	delivery_note: str
	stock_note: str
	# the goods are ordered from a supplier once the shopper buys them.
	from_supplier: bool


# one picture of a category's slideshow.
class Slide(TypedDict):
	image: str
	heading: str
	description: str
	url: str | None


# what may be taken instead of an item: the same one, new, or another size of its page.
class ExchangeChoice(TypedDict):
	item_code: str
	label: str
	# "in_stock", "sold_out" or "current".
	state: str


class ExchangeChoices(TypedDict):
	same: bool
	# The name of the choice, in the shopper's language.
	option: str | None
	choices: list[ExchangeChoice]


class NeoAddress(TypedDict):
	# the house number, where the site keeps it apart from the street (erpnextswiss), and the street and
	# number joined (localization/street.py).
	house_number: NotRequired[str]
	street_line: NotRequired[str]
	# the whole address as its country writes it, one part per line (localization/street.py).
	lines: NotRequired[list[str]]


class NeoOrderLine(TypedDict):
	# the stock the line comes from and the date it is expected, ready to show.
	source_note: NotRequired[str]
	sold_by: NotRequired[dict[str, str]]  # {"unit", "count": "2 boxes", "price": "per box"}
	# {"drawing", "notes"} of a gift card at its amount (commera_loyalty/card_page.py).
	gift_card: NotRequired[dict]
	gift_card_worth: NotRequired[float]  # what the card will hold, a code on the whole order taken off


class NeoShopperOrder(TypedDict):
	nothing_to_ship: bool  # no parcel carries this order: gift cards, a course
	# what the points and a gift card took off (commera_loyalty)
	deductions: list[dict]
	# `discounts` as a page adds them up: the one no code names too, before the VAT where the prices leave it out.
	order_discounts: list[dict]


class NeoShopperOrderDetail(TypedDict):
	# the method as the buyer reads it: « Credit Card », where `payment_mode` says « Stripe ».
	payment_name: str | None
	# how a transfer or account order is paid (commera_b2b/offline.py), None otherwise.
	payment_instructions: str | None
	payment_slip_url: str | None
	# the place it is collected from (pickup_places.describe_place), None for an order that is sent
	pickup: dict | None
	# the points it earned (commera_loyalty/buyer.py), None for a visitor or a shop without points.
	loyalty: dict | None
	# the gift cards it bought, with their codes (commera_loyalty/account.py); none through an old link.
	gift_cards: list[dict]
	# cards were ordered, and their codes come with the payment.
	gift_cards_due: bool
	# {"left", "until", "paid"} of the gift card that paid it (commera_loyalty/account.py).
	gift_card_left: dict | None
	# {"name", "url"} of the order whose item this one replaces (orders/exchanges.py). Nothing is due for it.
	exchange_of: dict | None


class NeoPricedCartLine(TypedDict):
	# the stock the line is sold from, and what the shopper reads about it.
	warehouse: str | None
	source_note: NotRequired[str]
	gift_card: NotRequired[dict]  # see OrderLine
	sold_by: NotRequired[dict[str, str]]  # see OrderLine
	gift_card_worth: NotRequired[float]


class NeoPricedCart(TypedDict):
	loyalty: NotRequired[LoyaltyState]
	# the lowest price of a delivery now: 0 once free, None when only the checkout can tell.
	# Absent when nothing travels.
	delivery_from: NotRequired[float | None]
	# What the rounding adds to the total or takes off it, in a cart whose prices hold their tax.
	rounding_adjustment: NotRequired[float]


class NeoCheckoutSummary(TypedDict):
	# what each payment method with a surcharge adds: {method: {"amount", "total", "included_tax"}}, empty when none has one.
	method_fees: dict[str, dict]
	# the instalment plans the buyer may choose for an invoice, with their surcharge, total and parts.
	installment_plans: list[dict]


class NeoProductCard(TypedDict):
	# the item of its first size, None where it has none.
	item_code: NotRequired[str | None]
	# set only when the product is on request: the merchant flagged it and it has no price.
	price_on_request: NotRequired[bool]
	# for a visitor of a shop that hides its prices (price is None) or takes quotes (guest_gates.py).
	prices_hidden: NotRequired[bool]
	quote_mode: NotRequired[bool]
	sign_in_to_order: NotRequired[bool]
	# the point of the picture a cropped card keeps, as a CSS object-position.
	image_position: NotRequired[str]
	# set only when a Pricing Rule discounts the product (webshop_catalog/promotion.py).
	promotion: NotRequired[ProductPromotion]
	# what follows is set only when it holds something (webshop_catalog/card_marks.py).
	price_from: NotRequired[str]  # "from {0}": its sizes do not cost the same, and `price` is the lowest
	top_saving: NotRequired[str]  # "up to -80%": its sizes do not save the same
	size_count: NotRequired[int]
	# add its one size, choose a size, ask for the e-mail of its return, ask for its price, or book it.
	action: NotRequired[Literal["add", "choose", "notify", "ask", "book"]]
	booking: NotRequired[str]  # the page where its day is chosen (booked_items.py)
	# "option" when what is chosen is not a size.
	choice: NotRequired[Literal["option"]]
	stock_line: NotRequired[StockLine]
	# "Second-hand" or "Refurbished", when every size is.
	condition: NotRequired[str]
	has_video: NotRequired[bool]
	reference: NotRequired[str]
	summary: NotRequired[str]


class NeoProductVariant(TypedDict):
	# set only when it applies: no price but a way to ask, or sold beyond an empty shelf.
	price_on_request: NotRequired[bool]
	prices_hidden: NotRequired[bool]  # see ProductCard
	sign_in_to_order: NotRequired[bool]  # see ProductCard
	backorder: NotRequired[bool]
	# set when the shopper picks where the size comes from (two stocks or more).
	sources: NotRequired[list[StockSource]]
	# the translated condition of a used or refurbished size; absent on a new one.
	condition: NotRequired[str]


class NeoProduct(TypedDict):
	# set only when it applies: no size priced, one flagged; `contact` says where to ask.
	price_on_request: NotRequired[bool]
	prices_hidden: NotRequired[bool]  # see ProductCard
	sign_in_to_order: NotRequired[bool]  # see ProductCard
	quote_mode: NotRequired[bool]
	catalogue_only: NotRequired[bool]  # the shop shows its products and sells none
	contact: NotRequired[dict]
	backorder: NotRequired[bool]
	# the parts that hold something: short_description, specifications, videos, tabs, offers.
	content: NotRequired[dict]
	# a text for each picture, in the pictures' order, and the shop's promises, where set.
	image_alts: NotRequired[list[str]]
	trust: NotRequired[dict]


class NeoCollection(TypedDict):
	# only when the collection has a slideshow.
	slides: NotRequired[list[Slide]]
	# only when the category has them: the picture at the top of its page, its text with its formatting (safe).
	banner: NotRequired[str]
	description_html: NotRequired[str]


class NeoReturnReason(TypedDict):
	# "exchange", "refund", and "shop" or "customer" for the way back.
	offers: list[str]
	paid_by: str


class NeoReturnOptions(TypedDict):
	# how the money goes back, what each item can be exchanged for and gives back, the label the shop pays
	# //// with ("swiss_post", "own" or "none") and the one the buyer pays, and where the goods may be brought back by hand.
	refund_method: str | None
	exchange: dict[str, ExchangeChoices]
	refunds: dict[str, float]
	coin: float  # what the total of the order is rounded to, 0 when it is not
	return_label: str
	buyer_label: str
	prepaid: list[
		str
	]  # the items that came with a label the shop pays: free to send back, whatever the reason
	in_store: str | None


class NeoPickupLocation(TypedDict):
	lines: list[str]  # the address as its country writes it, one part per line
	# what the merchant says to who comes, the opening hours in words, and when an order placed now is ready
	instructions: str
	hours: dict | None
	promise: dict | None


class NeoPaymentSession(TypedDict):
	# what the buyer's screen does next: "redirect", "qr" with TWINT's code to show in place, or
	# "embed" with the form of the gateway (Stripe, Wallee) to draw in the page, described by `embed`.
	action: str
	embed: dict | None
	qr_svg: str | None
	pairing_token: str | None
