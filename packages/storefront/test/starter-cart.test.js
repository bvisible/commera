import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';
import * as product_sdk from '../product.js';
import { make_return_form } from '../returns.js'; //// Neoffice

const STARTER_SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);

// Runs the Starter script and its alpine:init, and returns what it registers.
//// Neoffice — `sdk` and `dataset`: what the page tells the script, for the shop that sells nothing to its reader.
function load_starter({ sdk, dataset } = {}) {
	const stores = {};
	const components = {};
	const listeners = {};
	const context = {
		addEventListener() {},
		commera: sdk, //// Neoffice — what the page's bundle offers
		document: {
			documentElement: dataset && { dataset }, //// Neoffice — what the page says to its script
			addEventListener(name, listener) {
				listeners[name] = listener;
			},
		},
		Alpine: {
			store(name, store) {
				stores[name] = store;
			},
			data(name, component) {
				components[name] = component;
			},
		},
	};
	vm.createContext(context);
	vm.runInContext(readFileSync(STARTER_SCRIPT, 'utf8'), context);
	// //// Neoffice — ours, laid over it as the page loads them
	vm.runInContext(
		readFileSync(new URL('neo_storefront.js', STARTER_SCRIPT), 'utf8'),
		context,
	);
	listeners['alpine:init']();
	return { context, cart: stores.cart, components };
}

test('a wholesale quote without addresses saves a destination before payment', async () => {
	const { components, context } = load_starter();
	const payments = [];
	context.window = { location: {} };
	context.commera = {
		account: {
			save_address: async (address) => ({ ...address, name: 'Dock' }),
		},
		wholesale: {
			start_quote_payment: async (data) => {
				payments.push(data);
				return { order_url: '/confirm' };
			},
		},
	};
	const form = components.quote_review_pay({
		quote_name: 'Q-1',
		needs_address: true,
		addresses: [],
		default_country: 'Egypt',
		payment_methods: [{ id: 'COD', is_cod: true }],
		summary: { cash_on_delivery: { total: 115 } },
		po_no: 'PO-17',
	});
	form.$nextTick = () => {};
	assert.equal(form.address_pending, true);
	await form.pay();
	assert.equal(payments.length, 0);
	Object.assign(form.form, { city: 'Cairo', address_line1: '1 Market St' });
	await form.save_address();
	assert.equal(form.address_pending, false);
	assert.equal(form.addresses[0].label, '1 Market St, Cairo, Egypt');
	assert.equal(payments.length, 0);
	await form.pay();
	assert.equal(payments.length, 1);
	assert.equal(payments[0].billing_address, 'Dock');
	assert.equal(payments[0].shipping_address, 'Dock');
	assert.equal(payments[0].expected_total, 115);
	assert.equal(payments[0].po_no, 'PO-17');
	assert.equal(context.window.location.href, '/confirm');
});

// //// Neoffice — added test: the list says the address as the page does once read again.
test('an address saved on a quote is listed by its lines, house number and postal code included', async () => {
	const { components, context } = load_starter();
	context.commera = {
		account: {
			save_address: async (address) => ({
				...address,
				name: 'Home',
				address_title: 'Marie Rochat',
				lines: ['Rue du Midi 10', '1003 Lausanne'],
			}),
		},
	};
	const form = components.quote_review_pay({ quote_name: 'Q-1', needs_address: true, addresses: [] });
	form.$nextTick = () => {};
	Object.assign(form.form, { address_line1: 'Rue du Midi', city: 'Lausanne', country: 'Switzerland' });
	await form.save_address();
	assert.equal(form.addresses[0].label, 'Marie Rochat, Rue du Midi 10, 1003 Lausanne');
});

test('a failed address save keeps the quote and lets the buyer retry or cancel', async () => {
	const { components, context } = load_starter();
	context.commera = {
		account: {
			save_address: async () => {
				throw new Error('Try again');
			},
		},
	};
	const form = components.quote_review_pay({
		needs_address: true,
		addresses: [{ name: 'Office', label: 'London' }],
	});
	form.$nextTick = () => {};
	form.add_address();
	form.form.city = 'York';
	await form.save_address();
	assert.equal(form.error, 'Try again');
	assert.equal(form.form.city, 'York');
	assert.equal(form.address_pending, true);
	form.close_address();
	assert.equal(form.selected_address, 'Office');
	assert.equal(form.address_pending, false);
	assert.equal(form.error, '');
});

test('a new address in a secondary market starts in its country', () => {
	const { components } = load_starter();
	const book = components.address_book([], null, 'United Arab Emirates');
	book.edit();
	assert.equal(book.form.country, 'United Arab Emirates');
	book.edit({ name: 'ADDR-1', country: 'India' });
	assert.equal(book.form.country, 'India');
	assert.equal(components.address_book([], null, null).default_country, '');
});

//// Neoffice — a shop for businesses, or one that hides its prices, refuses a visitor's cart (guest_gates.py).
test('no cart is asked for where the shop refuses one', async () => {
	let asked = 0;
	const sdk = { cart: { get: async () => ({ total_quantity: ++asked }) } };
	const closed = load_starter({ sdk, dataset: { cart: 'closed' } }).cart;
	await closed.init();
	assert.equal(asked, 0);
	assert.equal(closed.status, 'ready');
	assert.equal(closed.count, 0);
	const open = load_starter({ sdk, dataset: {} }).cart;
	await open.init();
	assert.equal(asked, 1);
	assert.equal(open.count, 1);
});

//// Neoffice — the cart is open in two tabs, and a line shown here was taken out in the other one.
function open_in_two_tabs({ refusal, now }) {
	const asked = [];
	const refuse = async () => {
		throw Object.assign(new Error(refusal.message), refusal);
	};
	const get = async () => {
		asked.push('get');
		if (now instanceof Error) throw now;
		return typeof now === 'function' ? now() : now;
	};
	const sdk = { cart: { get, update_lines: refuse, remove_lines: refuse } };
	const { cart, context } = load_starter({ sdk });
	const told = [];
	context.CustomEvent = class {
		constructor(name, { detail }) {
			Object.assign(this, { name, detail });
		}
	};
	context.dispatchEvent = ({ name, detail }) => told.push([name, detail]);
	const line = { line_id: 'e57eic3j1e', item_code: 'SOLD', qty: 1 };
	cart.cart = { lines: [line], total_quantity: 1 };
	return { cart, line, asked, told, line_gone: () => context.cart_line_gone(cart) };
}

const GONE = { status: 404, message: 'Cart line e57eic3j1e was not found.' };

test('a line taken out in another tab leaves this one, and the shopper is told', async () => {
	const kept = { lines: [{ line_id: 'k', qty: 2 }], total_quantity: 2 };
	const empty = { lines: [], total_quantity: 0 };
	// `null`: signed out in the other tab, the cart itself is gone.
	for (const now of [kept, empty, null]) {
		for (const change of ['add_one', 'remove']) {
			const { cart, line, told, line_gone } = open_in_two_tabs({ refusal: GONE, now });
			await cart[change](line);
			assert.equal(cart.cart, now);
			// The header of a site made with the builder counts the cart by this event.
			assert.deepEqual(told, [['commera:cart-updated', now]]);
			assert.equal(line_gone(), true);
			assert.equal(cart.error, '');
			assert.equal(cart.busy, false);
		}
	}
});

test('the word on a line that is gone leaves once the cart changes', async () => {
	const now = { lines: [{ line_id: 'k', qty: 2 }], total_quantity: 2 };
	const { cart, line, line_gone } = open_in_two_tabs({ refusal: GONE, now });
	assert.equal(line_gone(), false);
	await cart.remove(line);
	assert.equal(line_gone(), true);
	// The same product put back from its page: the cart's window opens on « Added to your cart ».
	cart.cart = { lines: [line, now.lines[0]], total_quantity: 3 };
	assert.equal(line_gone(), false);

	cart.cart = now;
	await cart.save(async () => {}, 'quantity:k');
	assert.equal(line_gone(), false);
});

test('a cart answered while this one is read again stays on screen', async () => {
	const newer = { lines: [{ line_id: 'n', qty: 1 }], total_quantity: 1, revision: 6 };
	const now = () => {
		cart.cart = newer;
		return { lines: [], total_quantity: 0, revision: 5 };
	};
	const { cart, line, line_gone } = open_in_two_tabs({ refusal: GONE, now });
	await cart.remove(line);
	assert.equal(cart.cart, newer);
	assert.equal(line_gone(), true);
});

test('any other refusal keeps the cart and its own words', async () => {
	const refusal = { status: 417, message: 'Requested: 3, In Stock: 2' };
	const { cart, line, asked, line_gone } = open_in_two_tabs({ refusal, now: {} });
	await cart.set_quantity(line, 3);
	assert.equal(cart.cart.lines[0], line);
	assert.equal(cart.error, 'Requested: 3, In Stock: 2');
	assert.equal(line_gone(), false);
	assert.deepEqual(asked, []);
});

test('a cart that cannot be read again says why', async () => {
	const now = new Error('Check your connection');
	const { cart, line, line_gone } = open_in_two_tabs({ refusal: GONE, now });
	await cart.remove(line);
	assert.equal(cart.error, 'Check your connection');
	assert.equal(line_gone(), false);
	assert.equal(cart.busy, false);
});

//// Neoffice — the cart's window said the rounded total: 25.10 under a line of 25.11.
test('the subtotal of the cart window is the one of the cart page', () => {
	const { cart, context } = load_starter();
	const page = context.order_summary();
	page.$store = { cart };
	const discounts = [{ label: 'WELCOME', amount: 7.2 }];
	for (const [priced, subtotal] of [
		[{ total: 25.1, items_total: 25.11, discounts: [] }, 25.11],
		[{ total: 64.8, items_total: 72, discounts }, 72],
		[{ total: 64.8, discounts }, 72],
		[null, 0],
	]) {
		cart.cart = priced;
		assert.equal(context.cart_subtotal(priced), subtotal);
		assert.equal(page.subtotal, subtotal);
	}
});

test('a cart with a line the market does not price is flagged', () => {
	const { cart } = load_starter();
	cart.cart = { lines: [{ available: true }, { available: true }] };
	assert.equal(cart.has_unavailable, false);
	cart.cart = { lines: [{ available: true }, { available: false }] };
	assert.equal(cart.has_unavailable, true);
	cart.cart = null;
	assert.equal(cart.has_unavailable, false);
});

//// Neoffice — the shopper reads why the payment waits: a price to ask for, or a market that does not sell.
test('a line whose price is asked for is not said to be unavailable', () => {
	const { cart, context } = load_starter();
	const read = (...lines) => {
		cart.cart = { lines };
		return [
			cart.has_unavailable,
			//// Neoffice — read from neo_storefront.js
			context.is_blocked_by_a_price(cart),
			context.is_blocked_by_a_market(cart),
		];
	};
	const sold = { available: true };
	const asked = { available: false, price_on_request: true };
	const gone = { available: false };
	assert.deepEqual(read(sold), [false, false, false]);
	assert.deepEqual(read(sold, asked), [true, true, false]);
	assert.deepEqual(read(sold, gone), [true, false, true]);
	assert.deepEqual(read(asked, gone), [true, true, true]);
	// In a cart that is a request it is asked for with the others.
	assert.deepEqual(read({ available: false, on_request: true }), [
		false,
		false,
		false,
	]);
	cart.cart = null;
	//// Neoffice — an empty cart waits for nothing
	assert.equal(context.is_blocked_by_a_price(cart), false);
	assert.equal(context.is_blocked_by_a_market(cart), false);
});

test('a line is over stock once the whole cart asks for more than is left', () => {
	const { cart } = load_starter();
	const line = (values) => ({ item_code: 'SKU-1', available: true, ...values });
	const is_over_stock = (...lines) => {
		cart.cart = { lines };
		return lines.map((entry) => cart.is_over_stock(entry));
	};
	const cases = [
		[{ qty: 5, quantity_available: 5 }, false],
		[{ qty: 5, quantity_available: 1 }, true],
		[{ qty: 1, quantity_available: 0 }, true],
		[{ qty: 1, quantity_available: -2 }, true],
		[{ qty: 3, quantity_available: 2.5 }, true],
		[{ qty: 5, quantity_available: null }, false],
		[{ qty: 5, quantity_available: 0, available: false }, false],
	];
	for (const [values, expected] of cases) {
		assert.deepEqual(
			is_over_stock(line(values)),
			[expected],
			JSON.stringify(values),
		);
	}
	assert.deepEqual(
		is_over_stock(
			line({ qty: 2, quantity_available: 3 }),
			line({ qty: 2, quantity_available: 3 }),
			line({ item_code: 'SKU-2', qty: 2, quantity_available: 3 }),
		),
		[true, true, false],
	);
});

test('a code a market switch removed is a notice, not a chip', () => {
	const { context } = load_starter();
	const summary = context.order_summary();
	const codes = [
		{ code: 'GULF10', applied: true, removed: false },
		{ code: 'INDIA20', applied: false, removed: true, reason: 'Not here.' },
	];
	summary.$store = { cart: { cart: { discount_codes: codes } } };
	assert.deepEqual(
		summary.discount_codes.map((code) => code.code),
		['GULF10'],
	);
	assert.deepEqual(
		summary.removed_codes.map((code) => code.code),
		['INDIA20'],
	);
});

test('inclusive summary keeps the line price before and after the address step', () => {
	const { context } = load_starter();
	const component = context.order_summary();
	component.$store = {
		cart: {
			cart: {
				total: 700,
				items_total: 699.95,
				discounts: [],
				taxes: [
					{ description: 'VAT 15% (included)', amount: 91.3, included: true },
				],
			},
		},
	};
	assert.equal(component.subtotal, 699.95);
	assert.equal(component.cart_taxes[0].included, true);
	component.summary = { items_total: 699.95, total: 700 };
	assert.equal(component.subtotal, 699.95);
	assert.equal(component.cart_taxes.length, 0);
});

// //// Neoffice — upstream's « a cart link discount code is applied once » is gone: link-codes.test.js says what we do.
test('adding to cart fires fbq, gtag, and lsAnalytics events', async () => {
	const { context, components } = load_starter();
	const calls = { fbq: [], gtag: [], ls: [], events: [] };
	context.fbq = (...args) => calls.fbq.push(args);
	context.gtag = (...args) => calls.gtag.push(args);
	context.lsAnalytics = { track: (...args) => calls.ls.push(args) };
	context.setTimeout = () => {};
	context.CustomEvent = class {
		constructor(name, init) {
			this.name = name;
			this.detail = init?.detail;
		}
	};
	context.dispatchEvent = (event) => calls.events.push(event);
	context.commera = {
		product: { select_variant: (p) => p.variants[0] },
		cart: { add_lines: async () => ({}) },
	};
	context.Alpine.store = () => ({ quantity_of: () => 0 });

	const form = components.product_form({
		id: 'PROD-1',
		currency: 'SAR',
		price: 120,
		options: [],
		variants: [
			{ id: 'SKU-1', price: 120, available: true, quantity_available: 5 },
		],
		variant_id: 'SKU-1',
		in_wishlist: false,
		is_guest: true,
	});
	form.qty = 2;

	await form.add_to_cart();

	assert.deepEqual(structuredClone(calls.fbq), [
		[
			'track',
			'AddToCart',
			{
				content_ids: ['SKU-1'],
				content_type: 'product',
				value: 240,
				currency: 'SAR',
			},
		],
	]);
	assert.deepEqual(structuredClone(calls.gtag), [
		[
			'event',
			'add_to_cart',
			{
				currency: 'SAR',
				value: 240,
				items: [{ item_id: 'SKU-1', price: 120, quantity: 2 }],
			},
		],
	]);
	assert.deepEqual(structuredClone(calls.ls), [
		[
			'add_to_cart',
			{ item_code: 'SKU-1', qty: 2, value: 240, currency: 'SAR' },
		],
	]);
});

//// Neoffice — what each item should become, one word and the photos, in place of upstream's comment per item.
function open_order({ address = 'https://shop.test/detail?order_id=SO-001', ...orders } = {}) {
	const { context, components } = load_starter();
	const page = { reloads: 0, focused: 0, address };
	const reload = () => {
		page.reloads += 1;
	};
	context.location = { href: address, reload };
	context.history = {
		state: null,
		replaceState: (_state, _title, url) => {
			page.address = url;
		},
	};
	context.commera = { orders: { make_return_form, ...orders } }; //// Neoffice
	const detail = components.order_detail({
		name: 'SO-001',
		currency: 'INR',
		returns: { //// Neoffice
			items: [{ item_code: 'SKU-1', max_qty: 2, rate: 500 }],
			reasons: [
				{ name: 'r1', label: 'Too small', offers: ['refund'], paid_by: 'customer' },
				{ name: 'r2', label: 'Broken', offers: ['refund'], paid_by: 'shop' },
			],
		},
	});
	detail.$nextTick = (fn) => fn();
	detail.$refs = {}; //// Neoffice
	const focus = () => {
		page.focused += 1;
	};
	detail.$root = { querySelector: () => ({ focus }) };
	detail.init();
	return { detail, page }; //// Neoffice
}

test('a return is asked with what each item should become, one word and its photos', async () => {
	const submitted = [];
	const { detail, page } = open_order({
		request_return: async (name, items, more) => submitted.push({ name, items, more }),
	});
	assert.equal(detail.show_return, false);

	// Nothing leaves before each item has its answers: the first one missing takes the focus.
	await detail.request_return();
	assert.equal(submitted.length, 0); //// Neoffice
	assert.equal(page.focused, 1);

	detail.back.choose_reason('SKU-1', 'r2'); //// Neoffice
	detail.back.word = '  Sleeves were tight  ';
	detail.back.photos = ['data:image/jpeg;base64,AA=='];
	await detail.request_return();

	assert.deepEqual(structuredClone(submitted), [
		{
			name: 'SO-001',
			items: [{ item_code: 'SKU-1', qty: 2, reason: 'r2', wish: 'refund' }], //// Neoffice
			more: {
				word: 'Sleeves were tight',
				photos: ['data:image/jpeg;base64,AA=='],
			},
		},
	]);
	assert.equal(page.reloads, 1); //// Neoffice
});

test('a refused return keeps the drawer and says why', async () => {
	const { detail, page } = open_order({
		request_return: async () => {
			throw new Error('Too late');
		},
	});
	detail.toggle_return();
	detail.back.choose_reason('SKU-1', 'r1');
	await detail.request_return();
	assert.equal(detail.error, 'Too late');
	assert.equal(detail.show_return, true);
	assert.equal(detail.busy, false);
	assert.equal(page.reloads, 0);
	detail.close_return();
	detail.toggle_return();
	assert.equal(detail.error, '');
});

test('the address of a return opens the drawer once', () => {
	const { detail, page } = open_order({
		address: 'https://shop.test/detail?order_id=SO-001&return=1&item=SKU-1',
	});
	assert.equal(detail.show_return, true);
	assert.equal(page.address, 'https://shop.test/detail?order_id=SO-001');
});

//// Neoffice — « Buy again »
test('buying an order again fills the cart, opens it and says what is no longer sold', async () => {
	const { context, components } = load_starter();
	const lines = [{ item_code: 'SKU-1', qty: 2 }];
	const added = [];
	const events = [];
	context.CustomEvent = class {
		constructor(type, options) {
			Object.assign(this, { type, ...options });
		}
	};
	context.dispatchEvent = (event) => events.push(event);
	context.commera = { //// Neoffice
		cart: { add_lines: async (sent) => added.push(sent) },
		orders: { make_return_form },
	};
	const detail = components.order_detail({
		name: 'SO-001',
		buy_again: { lines, left_out: ['Old lamp'] },
	});

	await detail.buy_again();

	assert.deepEqual(structuredClone(added), [lines]);
	assert.equal(events[0].type, 'open-cart');
	assert.equal(detail.left_out, 'Old lamp');

	context.commera.cart.add_lines = async () => {
		throw new Error('Not for sale');
	};
	await detail.buy_again();
	assert.equal(detail.error, 'Not for sale');
	assert.equal(events.length, 1);
});

test('the option picker falls through to an available variant and names it in the URL', () => {
	const { context, components } = load_starter();
	context.URL = URL;
	context.location = {
		href: 'https://shop.test/en/products/shirt-blue?size=S',
	};
	context.history = {
		state: null,
		replaceState(_state, _title, url) {
			context.location.href = String(url);
		},
	};
	context.commera = { product: product_sdk };
	const make_variant = (size, material, available) => ({
		id: `SHIRT-${size}-${material}`,
		options: [
			{ name: 'Size', value: size },
			{ name: 'Material', value: material },
		],
		available,
	});
	const form = components.product_form({
		options: [
			{ name: 'Colour', values: [{ name: 'Blue', handle: 'shirt-blue' }] },
			{
				name: 'Size',
				values: [
					{ name: 'S', value: 'S' },
					{ name: 'M', value: 'M' },
				],
			},
			{
				name: 'Material',
				values: [
					{ name: 'Cotton', value: 'Cotton' },
					{ name: 'Linen', value: 'Linen' },
				],
			},
		],
		variants: [
			make_variant('S', 'Cotton', true),
			make_variant('S', 'Linen', false),
			make_variant('M', 'Linen', true),
		],
		variant_id: 'SHIRT-S-Cotton',
	});

	assert.equal(form.variant.id, 'SHIRT-S-Cotton');
	assert.equal(form.get_selected_name(1), 'Cotton');
	assert.equal(form.is_available(1, 1), false);
	assert.equal(form.is_available(0, 1), true);

	form.select_option(0, 1);

	assert.equal(form.variant.id, 'SHIRT-M-Linen');
	assert.ok(form.is_selected(1, 1));
	assert.equal(
		context.location.href,
		'https://shop.test/en/products/shirt-blue?variant=SHIRT-M-Linen',
	);
});

test('a search result reads "From" only when its price varies', () => {
	const { components, context } = load_starter();
	context.commera = { format: { money: (amount) => `$&${amount}` } };
	const { money } = components.typeahead();
	assert.equal(money({ price: 5, price_varies: true }, 'From {0}'), 'From $&5');
	assert.equal(money({ price: 5, price_varies: false }, 'From {0}'), '$&5');
	assert.equal(money({ price: 5, price_varies: true }), '$&5');
	assert.equal(money({ price: null, price_varies: false }, 'From {0}'), '');
});

//// Neoffice — the cart says how far a free delivery is; the sums come from the delivery rules (cart_delivery.py).
test('the way to a free delivery is a share of the sum that gives it', () => {
	const { cart } = load_starter();
	assert.equal(cart.free_delivery, null);
	cart.cart = { free_delivery_above: null, free_delivery_shortfall: 0 };
	assert.equal(cart.free_delivery, null);
	cart.cart = { free_delivery_above: 100, free_delivery_shortfall: 13 };
	assert.deepEqual({ ...cart.free_delivery }, { missing: 13, share: 87 });
	cart.cart = { free_delivery_above: 100, free_delivery_shortfall: 0 };
	assert.deepEqual({ ...cart.free_delivery }, { missing: 0, share: 100 });
	// A currency's rounding may leave a hair more missing than the sum itself.
	cart.cart = { free_delivery_above: 100, free_delivery_shortfall: 100.05 };
	assert.equal(cart.free_delivery.share, 0);
});

//// Neoffice — after « We removed the code », the code's tag stayed on the page until it was opened again.
test('a refused code leaves the tags of the checkout with the refusal', async () => {
	const { cart, components, context } = load_starter({
		sdk: {
			cart: { get: async () => ({ discount_codes: [] }) },
			checkout: {
				refresh: async () => ({ summary: { total: 52 } }),
				start_payment: async () => {
					throw Object.assign(new Error('We removed the code.'), {
						exc_type: 'CheckoutPriceChangedError',
					});
				},
			},
		},
	});
	context.sessionStorage = {
		getItem: () => null,
		setItem() {},
		removeItem() {},
	};
	cart.cart = { discount_codes: [{ code: 'ONCE' }] };
	const summary = components.order_summary();
	summary.$store = { cart };
	const checkout = context.checkout({
		saved_addresses: [],
		saved_countries: {},
		country: 'Switzerland',
		phone_countries: [],
		default_address_format: {},
	});
	checkout.$refs = {};
	checkout.$store = { cart };
	checkout.state = { is_store_pickup: true, summary: { total: 18 } };
	checkout.payment_method = 'Transfer';
	assert.equal(summary.discount_codes.length, 1);

	await checkout.pay();

	assert.equal(checkout.error, 'We removed the code.');
	assert.equal(checkout.state.summary.total, 52);
	assert.equal(summary.discount_codes.length, 0);
});
