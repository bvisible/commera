//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

// The most units of an item a line of the cart takes: the page says it before the cart refuses the addition.
const SCRIPTS = ['storefront.js', 'neo_storefront.js', 'product_cards.js'].map(
	(name) =>
		new URL(
			`../../../commera/public/themes/commera_standard/scripts/${name}`,
			import.meta.url,
		),
);

function open_shop({ limit = '100', lines = [] } = {}) {
	const stores = {};
	const components = {};
	const listeners = [];
	const added = [];
	const context = {
		addEventListener() {},
		dispatchEvent() {},
		setTimeout() {},
		CustomEvent: class {},
		document: {
			documentElement: { dataset: limit ? { lineLimit: limit } : {} },
			addEventListener: (name, listener) =>
				name === 'alpine:init' && listeners.push(listener),
			querySelector: () => null,
		},
		Alpine: {
			store: (name, store) => {
				if (store) stores[name] = store;
				return stores[name];
			},
			data: (name, component) => {
				components[name] = component;
			},
		},
		commera: {
			product: { select_variant: (product) => product.variants[0] },
			cart: {
				add_lines: async (asked) => {
					added.push(...JSON.parse(JSON.stringify(asked)));
					return {};
				},
			},
		},
	};
	context.globalThis = context;
	vm.createContext(context);
	for (const script of SCRIPTS)
		vm.runInContext(readFileSync(script, 'utf8'), context);
	for (const listener of listeners) listener();
	stores.cart.cart = { lines };
	return { components, added, sized_form: context.sized_form };
}

function open_form(shop, { available = null, ...more } = {}) {
	const form = shop.components.product_form({
		id: 'CARAFE',
		currency: 'CHF',
		price: 24,
		options: [],
		variants: [
			{
				id: 'CAR-1',
				price: 24,
				available: true,
				quantity_available: available,
			},
		],
		variant_id: 'CAR-1',
		...more,
	});
	// What the product page, the gift card's and the window of a size wrap upstream's form in (product_cards.js).
	return shop.sized_form(form, { sizes: {}, sources: {} });
}

function press_more(form, times) {
	for (let press = 0; press < times; press++) form.add_one();
}

test('the counter stops at the most units a line takes, and says so', () => {
	const form = open_form(open_shop());
	press_more(form, 99);
	assert.deepEqual([form.qty, form.at_line_limit], [100, false]);
	press_more(form, 1);
	assert.deepEqual([form.qty, form.at_line_limit], [100, true]);
	assert.equal(form.at_stock_limit, false);
});

test('the limit is the one the merchant set', () => {
	const form = open_form(open_shop({ limit: '250' }));
	press_more(form, 300);
	assert.equal(form.qty, 250);
});

test('a page that says no limit counts on, the cart still decides', () => {
	const form = open_form(open_shop({ limit: '' }));
	press_more(form, 150);
	assert.deepEqual([form.qty, form.at_line_limit], [151, false]);
});

test('a stock smaller than the limit answers for itself', () => {
	const form = open_form(open_shop(), { available: 3 });
	press_more(form, 5);
	assert.deepEqual(
		[form.qty, form.at_stock_limit, form.at_line_limit],
		[3, true, false],
	);
});

test('a stock larger than the limit is not what stops the counter', () => {
	const form = open_form(open_shop({ limit: '5' }), { available: 12 });
	press_more(form, 9);
	assert.deepEqual(
		[form.qty, form.at_stock_limit, form.at_line_limit],
		[5, false, true],
	);
});

test('what the cart holds already counts, on the line the addition would join', () => {
	const line = { item_code: 'CAR-1', warehouse: null, attributes: {}, qty: 8 };
	const form = open_form(open_shop({ limit: '10', lines: [line] }));
	press_more(form, 5);
	assert.deepEqual([form.qty, form.at_line_limit], [2, true]);
});

test('a full line takes nothing more: the button says it and asks the cart nothing', async () => {
	const line = { item_code: 'CAR-1', attributes: {}, qty: 10 };
	const shop = open_shop({ limit: '10', lines: [line] });
	const form = open_form(shop);
	await form.add_to_cart();
	assert.deepEqual([form.qty, form.at_line_limit], [1, true]);
	assert.deepEqual(shop.added, []);
});

test('a gift card of another amount is another line, with its own limit', async () => {
	const line = {
		item_code: 'CAR-1',
		attributes: { gift_card_amount: '50' },
		qty: 10,
	};
	const shop = open_shop({ limit: '10', lines: [line] });
	const form = open_form(shop, { gift_card: { amounts: [50, 80], start: 80 } });
	await form.add_to_cart();
	assert.equal(form.at_line_limit, false);
	assert.deepEqual(shop.added, [
		{ item_code: 'CAR-1', qty: 1, attributes: { gift_card_amount: 80 } },
	]);
	form.gift_amount = 50;
	await form.add_to_cart();
	assert.equal(form.at_line_limit, true);
	assert.equal(shop.added.length, 1);
});

test('a shop that takes requests has the same limit: its cart is the same', () => {
	const form = open_form(open_shop({ limit: '4' }), { as_request: true });
	press_more(form, 9);
	assert.deepEqual([form.qty, form.at_line_limit], [4, true]);
});

test('the counter of a card in the list view stops there too', () => {
	const card = open_shop({ limit: '3' }).components.product_card();
	press_more(card, 5);
	assert.deepEqual([card.qty, card.at_line_limit], [3, true]);
	card.qty = 2;
	assert.equal(card.at_line_limit, false);
});
