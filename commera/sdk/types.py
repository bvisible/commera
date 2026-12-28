from datetime import date, datetime
from typing import Any, Literal, NotRequired, TypedDict  # //// Neoffice — Literal added

__all__ = [
	"Address",
	"AddressFormat",
	"Cart",
	"CartLine",
	"CartLineProduct",
	"CatalogItem",
	"Charge",
	"ChargeSummary",
	"CheckoutItem",
	"CheckoutResult",
	"CheckoutState",
	"CheckoutSummary",
	"Collection",
	"ContentPage",
	"ContentPageLink",
	"Country",
	"CustomerAddress",
	"CustomerProfile",
	"Discount",
	"DiscountAllocation",
	"DiscountInput",
	"FacetValue",
	"FooterSection",
	"Language",
	"Localization",
	"MarketCountries",
	"Menu",
	"MenuItem",
	"NewCartLine",
	"Order",
	"OrderLine",
	"OrderTracking",
	"PaymentMethod",
	"PaymentSession",
	"PickupLocation",
	"PlacedOrder",
	"PriceFacet",
	"PricedCart",
	"PricedCartLine",
	"Product",
	"ProductCard",
	"ProductFacets",
	"ProductOption",
	"ProductOptionValue",
	"ProductPage",
	"ProductVariant",
	"Rating",
	"ReturnOptions",
	"ReturnReason",
	"SearchResults",
	"SelectedOption",
	"ShippingOption",
	"ShippingOptions",
	"Shop",
	"ShopperOrder",
	"ShopperOrderDetail",
	"ShopperOrderPage",
	"Sitemap",
	"SitemapEntry",
	"Stage",
	"StockLine",  # //// Neoffice
	"StockSource",  # //// Neoffice
	"TrackingEvent",
	"Typeahead",
	"TypeaheadLink",
	"Wishlist",
]


class Charge(TypedDict):
	"""Included taxes set included=True. Other taxes and plugin fees omit it."""

	description: str
	amount: float
	included: NotRequired[bool]


class TaxGroup(TypedDict):
	"""One line a buyer reads, with the tax rows behind it. `total` is the sum of `lines`."""

	label: str
	total: float
	lines: list[dict]


class TaxSummary(TypedDict):
	"""Taxes added on top of prices, and taxes already inside them. A group with no tax is None."""

	added: TaxGroup | None
	included: TaxGroup | None


class Stage(TypedDict):
	key: str
	label: str


class Address(TypedDict):
	name: str
	address_title: str | None
	address_line1: str
	address_line2: str | None
	city: str
	state: str | None
	pincode: str | None
	country: str
	phone: str | None
	# //// Neoffice — the house number, where the site keeps it apart from the street (erpnextswiss), and the street and
	# number joined (localization/street.py).
	house_number: NotRequired[str]
	street_line: NotRequired[str]
	# //// Neoffice — the whole address as its country writes it, one part per line (localization/street.py).
	lines: NotRequired[list[str]]


class OrderLine(TypedDict):
	line_id: str
	item_code: str
	# In the request language; `size` stays the source value.
	title: str
	size: str | None
	qty: float
	delivered_qty: float
	rate: float
	amount: float
	image: str | None
	discount: float
	attributes: dict[str, str]
	# //// Neoffice — the stock the line comes from and the date it is expected, ready to show.
	source_note: NotRequired[str]
	sold_by: NotRequired[dict[str, str]]  # //// Neoffice — {"unit", "count": "2 boxes", "price": "per box"}
	# //// Neoffice — {"drawing", "notes"} of a gift card at its amount (commera_loyalty/card_page.py).
	gift_card: NotRequired[dict]
	gift_card_worth: NotRequired[float]  # what the card will hold, a code on the whole order taken off


class ShopperOrder(TypedDict):
	"""Money is in `currency`; the `base_` totals are in the company currency."""

	name: str | int
	customer: str
	customer_name: str
	email: str | None
	phone: str | None
	# The order's shipping address, else its billing one; None when it has neither.
	shipping_address: Address | None
	placed_on: date
	order_type: str
	currency: str
	total: float
	net_total: float
	grand_total: float
	rounded_total: float
	rounding_adjustment: float
	base_grand_total: float
	base_rounded_total: float
	payment_mode: str | None
	payment_state: str
	# The gateway's receipt, such as an M-Pesa receipt; None for gateways whose ids stay hidden.
	payment_receipt: str | None
	payment_receipt_label: str | None
	is_paid: bool
	is_cancelled: bool
	nothing_to_ship: bool  # //// Neoffice — no parcel carries this order: gift cards, a course
	# The stored ladder value that order events fire on, e.g. "Shipped".
	status: str | None
	# The dashboard's badge for the order, so a card matches the order screen.
	stage: Stage
	shipping: float
	cod_charge: float
	plugin_fees: list[Charge]
	taxes: list[Charge]
	tax_summary: TaxSummary
	items: list[OrderLine]
	plugin_fields: dict[str, Any]
	discounts: list["DiscountAllocation"]
	# //// Neoffice — what the points and a gift card took off (commera_loyalty)
	deductions: list[dict]
	attributes: dict[str, str]


class ShopperOrderDetail(ShopperOrder):
	access: str
	# //// Neoffice — how a transfer or account order is paid (commera_b2b/offline.py), None otherwise.
	payment_instructions: str | None
	payment_slip_url: str | None
	# //// Neoffice — the place it is collected from (pickup_places.describe_place), None for an order that is sent
	pickup: dict | None
	# //// Neoffice — the points it earned (commera_loyalty/buyer.py), None for a visitor or a shop without points.
	loyalty: dict | None
	# //// Neoffice — the gift cards it bought, with their codes (commera_loyalty/account.py); none through an old link.
	gift_cards: list[dict]
	# //// Neoffice — cards were ordered, and their codes come with the payment.
	gift_cards_due: bool
	# //// Neoffice — {"left", "until", "paid"} of the gift card that paid it (commera_loyalty/account.py).
	gift_card_left: dict | None


class Order(ShopperOrder):
	tags: list[str]


class ShopperOrderPage(TypedDict):
	orders: list[ShopperOrder]
	total: int
	page: int
	page_size: int


class CustomerAddress(Address):
	# The person to address: address_title, or the shopper's name when checkout generated the title.
	recipient_name: str | None
	address_type: str
	email_id: str | None
	is_primary_address: bool
	is_shipping_address: bool
	plugin_fields: dict[str, Any]


class CustomerProfile(TypedDict):
	email: str
	first_name: str
	last_name: str | None
	full_name: str
	phone: str | None


class CartLine(TypedDict):
	item_code: str
	title: str
	qty: float
	rate: float
	amount: float
	discount: float
	attributes: dict[str, str]


class Cart(TypedDict):
	name: str
	customer: str | None
	currency: str
	items: list[CartLine]
	discounts: list["DiscountAllocation"]
	attributes: dict[str, str]
	total: float
	grand_total: float
	plugin_fields: dict[str, Any]


class DiscountInput(TypedDict, total=False):
	title: str
	# "Code" or "Automatic".
	method: str
	# "Amount Off Products", "Amount Off Order", "Buy X Get Y" or "Free Shipping".
	discount_type: str
	# "Percentage" or "Fixed Amount".
	value_type: str
	value: float
	maximum_discount: float
	# {"role": "Applies To" | "Excluded" | "Buys" | "Gets", "target_type": "Item" | "Item Group" | "Brand", "target"}
	targets: list[dict]
	tiers: list[dict]
	starts_on: date
	ends_on: date | None


class Discount(DiscountInput, total=False):
	name: str
	# Active, Scheduled, Expired, Used Up or Disabled.
	status: str
	# Product, Order or Shipping.
	discount_class: str
	codes: list[str]
	times_used: int
	discount_given: float
	sales: float


class DiscountAllocation(TypedDict):
	discount: str
	code: str | None
	title: str
	# Product, Order or Shipping.
	discount_class: str
	amount: float
	# The cart line's idx for a product discount.
	line: int | None


class NewCartLine(TypedDict, total=False):
	item_code: str
	qty: int
	attributes: dict[str, str]
	# Whether the line goes to checkout; True when left out.
	selected: bool
	# //// Neoffice — the stock source chosen; left out, the first one that covers the quantity.
	warehouse: str | None


class CartLineProduct(TypedDict):
	"""The published product that sells a cart line's item."""

	handle: str
	title: str
	# The colour and size in the request language, e.g. "Black · M".
	variant_title: str
	image: str | None


class PricedCartLine(TypedDict):
	line_id: str
	item_code: str
	title: str
	qty: int
	selected: bool
	# //// Neoffice — the stock the line is sold from, and what the shopper reads about it.
	warehouse: str | None
	source_note: NotRequired[str]
	gift_card: NotRequired[dict]  # //// Neoffice — see OrderLine
	sold_by: NotRequired[dict[str, str]]  # //// Neoffice — see OrderLine
	gift_card_worth: NotRequired[float]  # //// Neoffice
	attributes: dict[str, str]
	price: float
	rate: float
	# Per unit.
	code_discount: float
	# The Commera Discount on this line.
	discount: str | None
	amount: float
	# False when the market prices the item in neither list: priced at 0, and checkout refuses it.
	available: bool
	# None when no published product sells the item any more.
	product: CartLineProduct | None
	quantity_available: float | None


class DiscountRow(TypedDict):
	# The code, or the automatic discount's title; None for a discount ERPNext gave on its own.
	label: str | None
	amount: float
	# //// Neoffice — "points" or "gift_card": the label reads alone (commera_loyalty).
	kind: NotRequired[str]


# //// Neoffice — the shopper's loyalty points (commera_loyalty)
class LoyaltyState(TypedDict):
	# Absent for a visitor who has no balance here.
	points: NotRequired[int]
	usable: NotRequired[int]
	factor: NotRequired[float]
	value: NotRequired[float]
	program: NotRequired[str]
	used: NotRequired[int]
	used_value: NotRequired[float]
	# //// Neoffice — the same two counts as a page writes them.
	number: NotRequired[str]
	used_number: NotRequired[str]
	left_text: NotRequired[str]
	# //// Neoffice — the points this cart earns, and the gauge of the signed-in buyer.
	earn: dict | None
	standing: NotRequired[dict | None]


class PricedCart(TypedDict):
	"""Before shipping and exclusive tax; inclusive tax stays in the line price."""

	name: str
	version: str
	# Counts every change, lines cleared by a placed order included; set_lines takes it.
	revision: int
	attributes: dict[str, str]
	loyalty: NotRequired[LoyaltyState]  # //// Neoffice
	# The handle of the market the cart is priced in; its currency, never converted.
	market: str | None
	currency: str
	# {"code", "title", "discount_class", "applied", "reason", "removed"}; reason says why an unapplied
	# code gives nothing. removed: dropped by a market switch, and gone from the next read.
	discount_codes: list[dict]
	# {"title", "amount"} of each automatic discount the cart gets.
	automatic_discounts: list[dict]
	lines: list[PricedCartLine]
	total_quantity: int
	discounts: list[DiscountRow]
	subtotal: float
	order_discount: float
	total: float
	# Present together only when the cart has inclusive tax.
	items_total: NotRequired[float]
	taxes: NotRequired[list[Charge]]
	tax_summary: NotRequired[TaxSummary]
	# {"label", "total"} of the GST added once the buyer gives an address; None when no GST is added.
	estimated_tax: dict | None
	# The store Shipping Rule's free band, judged after every discount; None when it has none.
	free_delivery_above: float | None
	free_delivery_shortfall: float
	# //// Neoffice — the lowest price of a delivery now: 0 once free, None when only the checkout can tell.
	# //// Absent when nothing travels.
	delivery_from: NotRequired[float | None]


class ChargeSummary(TypedDict):
	subtotal: float
	# Before discount codes; see discounts.
	items_total: float
	discounts: list[DiscountRow]
	shipping_discounts: list[DiscountRow]
	shipping: float
	cod_charge: float
	plugin_fees: list[Charge]
	taxes: list[Charge]
	tax_summary: TaxSummary
	discount_amount: float
	rounding_adjustment: float
	total: float
	free_delivery_above: float | None
	free_delivery_shortfall: float
	# //// Neoffice — at the checkout, the points this total takes and earns (commera_loyalty).
	loyalty: NotRequired[LoyaltyState]


class CheckoutSummary(ChargeSummary):
	cash_on_delivery: ChargeSummary
	# //// Neoffice — what each payment method with a surcharge adds: {method: {"amount", "total", "included_tax"}}, empty when none has one.
	method_fees: dict[str, dict]
	# //// Neoffice — the instalment plans the buyer may choose for an invoice, with their surcharge, total and parts.
	installment_plans: list[dict]


class CatalogItem(TypedDict):
	item_code: str
	title: str
	product: str
	is_listed: bool
	price: float | None
	list_price: float | None
	# The sales UOM `price` buys one of, when it is not the stock UOM.
	unit: str | None
	currency: str
	available_qty: float
	# Drop-shipped or not stock-tracked: sellable whatever available_qty says.
	unlimited: bool


class Rating(TypedDict):
	average: float
	count: int


class ProductPromotion(TypedDict):
	# //// Neoffice — the fewest pieces that give a discount through an ERPNext Pricing Rule: 0 for one piece.
	min_qty: int
	text: str


class StockLine(TypedDict):
	# //// Neoffice — what the shop says of the stock: "In stock", "Only 3 pieces left", "On order, 10 days".
	text: str
	tone: Literal["green", "amber", "gray"]


class ProductCard(TypedDict):
	"""A published product as a shopper sees it in a grid. Image paths are site-relative or absolute."""

	id: str
	handle: str
	title: str
	vendor: str | None
	product_type: str | None
	color: str | None
	image: str | None
	hover_image: str | None
	# The request market's currency. `price` is None where the market has no price: not for sale.
	currency: str
	price: float | None
	compare_at_price: float | None
	# The sales UOM a price buys one of, when it is not the stock UOM and every size shares it.
	unit: str | None
	available: bool
	rating: Rating
	updated_at: str | None
	# //// Neoffice — the item of its first size, None where it has none.
	item_code: NotRequired[str | None]
	# //// Neoffice — set only when the product is on request: the merchant flagged it and it has no price.
	price_on_request: NotRequired[bool]
	# //// Neoffice — for a visitor of a shop that hides its prices (price is None) or takes quotes (guest_gates.py).
	prices_hidden: NotRequired[bool]
	quote_mode: NotRequired[bool]
	sign_in_to_order: NotRequired[bool]
	# //// Neoffice — the point of the picture a cropped card keeps, as a CSS object-position.
	image_position: NotRequired[str]
	# //// Neoffice — set only when a Pricing Rule discounts the product (webshop_catalog/promotion.py).
	promotion: NotRequired[ProductPromotion]
	# //// Neoffice — what follows is set only when it holds something (webshop_catalog/card_marks.py).
	price_from: NotRequired[str]  # "from {0}": its sizes do not cost the same, and `price` is the lowest
	top_saving: NotRequired[str]  # "up to -80%": its sizes do not save the same
	size_count: NotRequired[int]
	# //// Neoffice — add its one size, choose a size, ask for the e-mail of its return, ask for its price, or book it.
	action: NotRequired[Literal["add", "choose", "notify", "ask", "book"]]
	booking: NotRequired[str]  # //// Neoffice — the page where its day is chosen (booked_items.py)
	# //// Neoffice — "option" when what is chosen is not a size.
	choice: NotRequired[Literal["option"]]
	stock_line: NotRequired[StockLine]
	# //// Neoffice — "Second-hand" or "Refurbished", when every size is.
	condition: NotRequired[str]
	has_video: NotRequired[bool]
	reference: NotRequired[str]
	summary: NotRequired[str]


class FacetValue(TypedDict):
	value: str
	# Products with this value under every other selected filter.
	count: int


class OptionFacet(TypedDict):
	name: str
	values: list[FacetValue]


class PriceFacet(TypedDict):
	min: float
	max: float
	# The request market's currency, which `min` and `max` are in.
	currency: str


class CategoryFacet(TypedDict):
	# //// Neoffice — a category with the products a visitor finds in it, and the categories below it.
	value: str
	label: str
	count: int
	children: list["CategoryFacet"]


class ProductFacets(TypedDict):
	brands: list[FacetValue]
	colors: list[FacetValue]
	sizes: list[FacetValue]
	options: list[OptionFacet]
	price: PriceFacet
	# //// Neoffice — present except on a text search.
	categories: NotRequired[list[CategoryFacet]]
	# //// Neoffice — present only when a visible product carries a tag, and not on a text search.
	tags: NotRequired[list[FacetValue]]
	# //// Neoffice — present only when a visible product is second-hand, and not on a text search.
	condition: NotRequired[list[FacetValue]]


class ProductPage(TypedDict):
	products: list[ProductCard]
	total: int
	page: int
	page_size: int
	facets: ProductFacets


class SearchResults(ProductPage):
	query: str


class TypeaheadLink(TypedDict):
	title: str
	url: str


class Typeahead(TypedDict):
	query: str
	corrected_query: str | None
	products: list[ProductCard]
	categories: list[TypeaheadLink]


class ProductOptionValue(TypedDict, total=False):
	# `name` is the label in the request language; `value` is the source, the same in every language.
	name: str
	value: str
	# Colour values only: the sibling product's handle, whether it is this one, and its stock and swatch.
	handle: str
	selected: bool
	available: bool
	swatch: dict | None


class ProductOption(TypedDict):
	name: str
	values: list[ProductOptionValue]


# //// Neoffice — the whole class: one of the stocks a product is sold from, the store or a supplier's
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
	# //// Neoffice — the goods are ordered from a supplier once the shopper buys them.
	from_supplier: bool


class SelectedOption(TypedDict):
	name: str
	value: str


class ProductVariant(TypedDict):
	"""One sellable item of a product: a combination of its non-colour options."""

	id: str
	# `title` is the variant's label in the request language; `size` is its source value.
	title: str
	size: str
	# Select a variant by `options` values: two values can share a translated label.
	options: list[SelectedOption]
	# None where the request market has no price: the variant is unavailable there.
	price: float | None
	compare_at_price: float | None
	# The sales UOM `price` buys one of, when it is not the stock UOM.
	unit: str | None
	available: bool
	# None when the item is sold without stock tracking.
	quantity_available: float | None
	# //// Neoffice — set only when it applies: no price but a way to ask, or sold beyond an empty shelf.
	price_on_request: NotRequired[bool]
	prices_hidden: NotRequired[bool]  # //// Neoffice — see ProductCard
	sign_in_to_order: NotRequired[bool]  # //// Neoffice — see ProductCard
	backorder: NotRequired[bool]
	# //// Neoffice — set when the shopper picks where the size comes from (two stocks or more).
	sources: NotRequired[list[StockSource]]
	# //// Neoffice — the translated condition of a used or refurbished size; absent on a new one.
	condition: NotRequired[str]


class Product(TypedDict):
	"""One colour of a style: sibling colours are the colour option, the other options pick a variant."""

	id: str
	handle: str
	title: str
	vendor: str | None
	color: str | None
	description_html: str
	images: list[str]
	collection: dict | None
	currency: str
	# The lowest variant price; None where the request market prices no variant.
	price: float | None
	# The sales UOM a price buys one of, when it is not the stock UOM and every variant shares it.
	unit: str | None
	available: bool
	options: list[ProductOption]
	variants: list[ProductVariant]
	selected_variant_id: str | None
	rating: Rating
	seo: dict
	updated_at: str
	# //// Neoffice — set only when it applies: no size priced, one flagged; `contact` says where to ask.
	price_on_request: NotRequired[bool]
	prices_hidden: NotRequired[bool]  # //// Neoffice — see ProductCard
	sign_in_to_order: NotRequired[bool]  # //// Neoffice — see ProductCard
	quote_mode: NotRequired[bool]
	catalogue_only: NotRequired[bool]  # //// Neoffice — the shop shows its products and sells none
	contact: NotRequired[dict]
	backorder: NotRequired[bool]
	# //// Neoffice — the parts that hold something: short_description, specifications, videos, tabs, offers.
	content: NotRequired[dict]
	# //// Neoffice — a text for each picture, in the pictures' order, and the shop's promises, where set.
	image_alts: NotRequired[list[str]]
	trust: NotRequired[dict]


# //// Neoffice — one picture of a category's slideshow.
class Slide(TypedDict):
	image: str
	heading: str
	description: str
	url: str | None


class Collection(TypedDict):
	handle: str
	title: str
	description: str
	image: str | None
	seo: dict
	updated_at: str
	# //// Neoffice — only when the collection has a slideshow.
	slides: NotRequired[list[Slide]]
	# //// Neoffice — only when the category has them: the picture at the top of its page, its text with its formatting (safe).
	banner: NotRequired[str]
	description_html: NotRequired[str]


class MenuItem(TypedDict):
	title: str
	type: str | None
	target: str | None
	url: str | None
	items: list["MenuItem"]


class Menu(TypedDict):
	handle: str
	title: str
	items: list[MenuItem]


class FooterSection(TypedDict):
	title: str
	links: list[dict[str, str]]


class Shop(TypedDict):
	name: str
	description: str
	currency: str
	country: str | None
	logo: str
	favicon: str
	menu: list[MenuItem]
	footer: list[FooterSection]


class Language(TypedDict):
	code: str
	name: str
	endonym: str
	direction: str


class Market(TypedDict):
	"""`default_language` and `languages` are language codes; `countries` are uppercase ISO codes."""

	handle: str
	title: str
	is_primary: bool
	default_language: str
	languages: list[str]
	countries: list[str]


class Localization(TypedDict):
	language: Language
	default_language: Language
	available_languages: list[Language]
	root_prefix: str
	prefix_codes: list[str]
	market: Market | None
	available_markets: list[Market]
	country: str | None


class Country(TypedDict):
	name: str
	title: str


class AddressFormat(TypedDict):
	states: list[str]
	state_label: str
	postcode_label: str


class MarketCountries(TypedDict):
	"""The countries another market sells to. An address there needs a switch to `market`.
	`title` labels the group: the market's name, or "Other countries" for the primary market."""

	market: str
	title: str
	currency: str
	countries: list[Country]


class ContentPage(TypedDict):
	"""A published Shop Web Page. `title` is the page title and `body_html` is sanitized HTML.
	`seo` has `title`, `custom_title` (the merchant set it), `description` and `noindex`, as on Product."""

	handle: str
	title: str
	body_html: str
	seo: dict
	updated_at: str


class ContentPageLink(TypedDict):
	handle: str
	title: str
	updated_at: str


class SitemapEntry(TypedDict):
	handle: str
	updated_at: str


class SitemapPage(TypedDict):
	# Handles of each returned kind.
	total: dict[str, int]
	page: int
	page_size: int


class Sitemap(SitemapPage, total=False):
	"""Only the asked kind, or every kind when none is asked."""

	products: list[SitemapEntry]
	collections: list[SitemapEntry]
	pages: list[SitemapEntry]


class Wishlist(TypedDict):
	products: list[ProductCard]
	count: int


class CheckoutItem(TypedDict):
	item_code: str
	title: str
	qty: float


class CheckoutState(TypedDict):
	cart: str
	# Changes with every checkout change; start_payment can require the version the buyer reviewed.
	version: str
	currency: str
	# The lines this version covers, for a review the buyer approves.
	items: list[CheckoutItem]
	email: str | None
	billing_address: Address | None
	shipping_address: Address | None
	is_store_pickup: bool
	store: str | None
	collector: dict | None  # //// Neoffice — {"name", "phone"}: who comes for it
	shipping_option: str | None
	# {"name", "tax_id"} the invoice bills; None for a personal invoice.
	business: dict | None
	summary: CheckoutSummary
	po_no: str | None


class ReturnReason(TypedDict):
	name: str
	label: str


class ReturnWindow(TypedDict):
	# The end of the last day, in the store's time zone.
	return_by: datetime
	is_open: bool
	# Units still to return, by item code.
	items: dict[str, float]


class ReturnOptions(TypedDict):
	can_return: bool
	# The first open window to close. Parcels delivered on different days each have their own.
	return_by: datetime | None
	windows: list[ReturnWindow]
	reasons: list[ReturnReason]
	returned_items: list[str]
	eligible: dict[str, float]
	pending_items: list[str]


class TrackingEvent(TypedDict):
	timestamp: datetime
	status: str | None
	location: str | None
	message: str | None


class OrderTracking(TypedDict, total=False):
	has_tracking: bool
	awb: str
	carrier: str | None
	status: str | None
	tracking_url: str | None
	events: list[TrackingEvent]


class ShippingOption(TypedDict):
	id: str
	title: str
	description: str | None
	provider: str | None
	amount: float
	original_amount: float | None
	is_free: bool
	min_delivery_date: str | None
	max_delivery_date: str | None
	phone_required: bool


class ShippingOptions(TypedDict):
	options: list[ShippingOption]
	selected: str | None
	reason: str | None


class PaymentMethod(TypedDict):
	id: str
	title: str
	is_cash_on_delivery: bool
	# The checkout asks for the phone number to charge, such as for M-Pesa.
	collects_phone: bool
	is_paid_in_store: bool  # //// Neoffice — an order collected in store, paid there
	note: str | None  # //// Neoffice — how it is paid, in words


class PickupLocation(TypedDict):
	id: str
	title: str
	address_line1: str
	address_line2: str | None
	city: str
	state: str | None
	pincode: str | None
	country: str
	phone: str | None
	lines: list[str]  # //// Neoffice — the address as its country writes it, one part per line
	directions_url: str | None
	# //// Neoffice — what the merchant says to who comes, the opening hours in words, and when an order placed now is ready
	instructions: str
	hours: dict | None
	promise: dict | None


class PaymentSession(TypedDict):
	redirect_url: str
	reference_id: str
	# //// Neoffice — what the buyer's screen does next: "redirect", "qr" with TWINT's code to show in place, or
	# "embed" with the form of the gateway (Stripe, Wallee) to draw in the page, described by `embed`.
	action: str
	embed: dict | None
	qr_svg: str | None
	pairing_token: str | None


class PlacedOrder(TypedDict):
	name: str
	link: str
	grand_total: float
	currency: str


class CheckoutPayment(TypedDict):
	"""`phone` is the full number charged, shown only to the cart's owner. `message` and `detail` explain
	a failed payment of a gateway that collects a phone; None otherwise."""

	collects_phone: bool
	reviewed_version: str | None
	phone: str | None
	amount: float
	currency: str
	reason_code: str | None
	message: str | None
	detail: str | None
	# A named receipt stays available after a partial or full refund.
	receipt: str | None
	receipt_label: str | None


class CheckoutResult(TypedDict):
	status: str
	order: PlacedOrder | None
	gateway: str | None
	# None for cash on delivery.
	payment: CheckoutPayment | None
