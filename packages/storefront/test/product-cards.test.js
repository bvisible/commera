//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';
import * as product from '../product.js';

const SCRIPTS = ['storefront.js', 'neo_storefront.js', 'product_cards.js'].map(
	(name) =>
		new URL(
			`../../../commera/public/themes/commera_standard/scripts/${name}`,
			import.meta.url,
		),
);
const LIST = 'https://shop.example.test/fr/products?sort_by=new';
const CARAFE = { product: 'CARAFE - Clear', item: 'CAR-1', handle: 'carafe' };
const APRON = {
	product: {
		id: 'APRON - Linen',
		handle: 'apron',
		title: 'Apron',
		currency: 'CHF',
		price: 42,
		options: [
			{
				name: 'Colour',
				values: [
					{ name: 'Linen', handle: 'apron', selected: true, available: true },
					{ name: 'Black', handle: 'apron-black', available: true },
				],
			},
			{
				name: 'Size',
				values: [
					{ name: 'S', value: 'S' },
					{ name: 'M', value: 'M' },
				],
			},
		],
		variants: [
			{
				id: 'APR-S',
				price: 42,
				available: true,
				options: [{ name: 'Size', value: 'S' }],
			},
			{
				id: 'APR-M',
				price: 45,
				available: false,
				options: [{ name: 'Size', value: 'M' }],
			},
		],
	},
	page: {
		sizes: {
			'APR-S': { stock: { text: 'In stock', tone: 'green' } },
			'APR-M': { stock: { text: 'Sold out', tone: 'gray' }, notify: true },
		},
		sources: {},
	},
};

function make_storage(kept = {}) {
	const values = new Map(
		Object.entries(kept).map(([key, value]) => [key, JSON.stringify(value)]),
	);
	return {
		getItem: (key) => values.get(key) ?? null,
		setItem: (key, value) => values.set(key, value),
		removeItem: (key) => values.delete(key),
		read: (key) => JSON.parse(values.get(key) ?? 'null'),
	};
}

// The shop as a page has it once its scripts ran: `calls` is what was asked of the server, `events` what the page told.
function open_shop({
	visitor = false,
	href = LIST,
	kept,
	seen,
	api = {},
} = {}) {
	const calls = [];
	const events = [];
	const listeners = {};
	const components = {};
	const record =
		(name, answer) =>
		async (...args) => {
			calls.push([name, ...args]);
			return answer?.(...args);
		};
	const localStorage = make_storage(kept);
	const dataset = visitor ? { visitor: '' } : {};
	const context = {
		URL,
		CustomEvent: class {
			constructor(type, { detail } = {}) {
				Object.assign(this, { type, detail });
			}
		},
		location: new URL(href),
		history: {
			state: null,
			replaceState(_state, _title, url) {
				context.location = new URL(url);
			},
		},
		localStorage,
		setTimeout: () => 0,
		document: {
			documentElement: { dataset },
			addEventListener: (type, listener) => {
				listeners[type] = [...(listeners[type] ?? []), listener];
			},
			querySelector: () => seen && { dataset: { seenProduct: seen } },
		},
		addEventListener: (type, listener) => {
			listeners[type] = [...(listeners[type] ?? []), listener];
		},
		removeEventListener() {},
		dispatchEvent: (event) => {
			events.push(event);
			for (const listener of listeners[event.type] ?? []) listener(event);
		},
		Alpine: {
			data: (name, component) => {
				components[name] = component;
			},
			store: () => ({ quantity_of: () => 0 }),
		},
		commera: {
			url: (path) => `/fr${path}`,
			product,
			cart: { add_lines: record('add', api.add) },
			wishlist: { add: record('save'), remove: record('unsave') },
			products: {
				get_choice: record('choice', api.choice ?? (() => APRON)),
				notify_when_in_stock: record('notify', api.notify),
				get_seen: record('seen', api.seen ?? (() => [])),
				draw_seen: record('draw', api.draw ?? (() => '<div></div>')),
			},
		},
	};
	context.globalThis = context;
	vm.createContext(context);
	for (const script of SCRIPTS)
		vm.runInContext(readFileSync(script, 'utf8'), context);
	const cards = [
		'product_card',
		'card_choice',
		'card_choice_form',
		'view_choice',
		'search_memory',
		'seen_products',
	];
	for (const listener of listeners['alpine:init'].slice(-1)) listener();
	for (const name of cards) assert.ok(components[name], name);

	const make_card = (data = CARAFE) => {
		const card = components.product_card();
		card.$root = { dataset: data };
		card.init();
		return card;
	};
	return {
		calls,
		events,
		context,
		dataset,
		localStorage,
		make_card,
		make: (name, ...args) => components[name](...args),
		finish: () => listeners['alpine:initialized'][0](),
		get_event: (type) => events.find((event) => event.type === type),
	};
}

const plain = (value) => JSON.parse(JSON.stringify(value));

test('one click adds the product, tells the page and opens no cart', async () => {
	const shop = open_shop();
	const card = shop.make_card({ ...CARAFE, price: '24', currency: 'CHF' });
	card.qty = 3;

	await card.add();

	assert.deepEqual(plain(shop.calls), [
		['add', [{ item_code: 'CAR-1', qty: 3 }]],
	]);
	assert.equal(card.added, true);
	assert.equal(card.qty, 1);
	assert.ok(shop.get_event('added-to-cart'));
	assert.equal(shop.get_event('open-cart'), undefined);
});

test('a refusal of the cart is said on the card, which stays as it was', async () => {
	const add = () => {
		throw new Error('Only 2 left');
	};
	const card = open_shop({ api: { add } }).make_card();

	await card.add();

	assert.deepEqual(
		[card.error, card.added, card.busy],
		['Only 2 left', false, false],
	);
});

test('a second click during the first one is not a second product', async () => {
	const shop = open_shop();
	const card = shop.make_card();

	await Promise.all([card.add(), card.add()]);

	assert.equal(shop.calls.length, 1);
});

test('several sizes open the window with none chosen', async () => {
	const shop = open_shop();
	await shop
		.make_card({ product: 'APRON - Linen', item: 'APR-S', handle: 'apron' })
		.choose();

	assert.deepEqual(plain(shop.calls), [['choice', 'apron']]);
	const window = shop.make('card_choice');
	window.show(shop.get_event('choose-size').detail);
	assert.equal(window.open, true);

	const form = shop.make('card_choice_form', window.choices[0]);
	assert.equal(form.variant, null);
	await form.add_to_cart();
	assert.equal(form.missing_option, true);
	assert.equal(shop.calls.length, 1); // nothing went in the cart
});

test('the chosen size goes in the cart, the window closes and the card says it', async () => {
	const shop = open_shop();
	const card = shop.make_card();
	await card.choose();
	const window = shop.make('card_choice');
	window.show(shop.get_event('choose-size').detail);
	const form = shop.make('card_choice_form', window.choices[0]);
	form.$dispatch = (type) => type === 'choice-added' && window.finish();

	form.select_option(0, 0);
	assert.equal(form.stock.text, 'In stock');
	await form.add_to_cart();

	assert.deepEqual(plain(shop.calls.at(-1)), [
		'add',
		[{ item_code: 'APR-S', qty: 1 }],
	]);
	assert.deepEqual([window.open, card.added], [false, true]);
	assert.equal(shop.context.location.href, LIST); // the address is the list's
});

test('a product opened again starts with no size chosen', async () => {
	const shop = open_shop();
	const window = shop.make('card_choice');
	window.show({ choice: APRON });
	const first = window.choices[0].turn;
	window.close();
	window.show({ choice: APRON });

	assert.notEqual(window.choices[0].turn, first);
});

test('another colour is read, and one that cannot be read leaves the window as it is', async () => {
	const black = { ...APRON, product: { ...APRON.product, handle: 'black' } };
	let answer = () => black;
	const shop = open_shop({ api: { choice: () => answer() } });
	const window = shop.make('card_choice');
	window.$nextTick = () => {};
	window.show({ choice: APRON });

	await window.change_product('apron');
	assert.equal(shop.calls.length, 0);
	await window.change_product('black');
	assert.equal(window.choices[0].product.handle, 'black');

	answer = () => {
		throw new Error('Could not reach the store.');
	};
	await window.change_product('apron');
	assert.equal(window.choices[0].product.handle, 'black');
	assert.equal(window.failure, 'Could not reach the store.');
});

test('a visitor signs in, comes back to the list, and the page finishes what he asked', async () => {
	const visitor = open_shop({ visitor: true });
	const card = visitor.make_card();
	await card.toggle_saved();
	await card.notify();

	assert.deepEqual(plain(visitor.calls), []);
	const [save, notify] = visitor.events.map((event) => event.detail.redirect);
	assert.equal(save, '/fr/products?sort_by=new&save_product=CARAFE+-+Clear');
	assert.equal(notify, '/fr/products?sort_by=new&notify_item=CAR-1');

	const href = new URL(save, LIST).href;
	const shopper = open_shop({ href });
	const his_card = shopper.make_card();
	await shopper.finish();
	assert.deepEqual(plain(shopper.calls), [['save', 'CARAFE - Clear']]);
	assert.equal(his_card.saved, true);
	assert.equal(shopper.context.location.href, LIST);

	// Someone who closed the window of the sign-in is not asked again.
	const still_visitor = open_shop({ href, visitor: true });
	await still_visitor.finish();
	assert.deepEqual(plain(still_visitor.calls), []);
	assert.equal(still_visitor.context.location.href, LIST);
});

test('a visitor who waits for a size of the window finishes on its page', async () => {
	const shop = open_shop({ visitor: true });
	const form = shop.make('card_choice_form', { ...APRON, turn: 1 });
	let redirect;
	form.$dispatch = (_type, detail) => {
		redirect = detail.redirect;
	};
	form.select_option(0, 1);
	assert.equal(form.closed, true);

	await form.notify_me();

	assert.equal(redirect, '/fr/products/apron?variant=APR-M&notify_me=1');
	assert.deepEqual(plain(shop.calls), []);
});

test('with nothing left to buy, the window offers the e-mail and asks for a size first', async () => {
	const gone = structuredClone(APRON);
	gone.product.price = 45;
	gone.product.variants[1].compare_at_price = 60;
	gone.page.sizes['APR-S'] = { ...gone.page.sizes['APR-M'] };
	const shop = open_shop();
	const form = shop.make('card_choice_form', { ...gone, turn: 1 });
	assert.equal(form.closed, true);
	assert.equal(form.compare_at_price, 60);

	await form.notify_me();
	assert.equal(form.missing_option, true);
	assert.deepEqual(plain(shop.calls), []);

	form.select_option(0, 1);
	await form.notify_me();
	assert.equal(form.missing_option, false);
	assert.deepEqual(plain(shop.calls), [['notify', 'APR-M']]);
	assert.equal(form.is_awaited, true);
});

test('a heart is set on every card of the product, and taken back', async () => {
	const shop = open_shop();
	const [card, same, other] = [
		CARAFE,
		CARAFE,
		{ ...CARAFE, product: 'APRON - Linen' },
	].map((data) => shop.make_card(data));

	await card.toggle_saved();
	assert.deepEqual([card.saved, same.saved, other.saved], [true, true, false]);
	await same.toggle_saved();
	assert.deepEqual([card.saved, same.saved], [false, false]);
	assert.deepEqual(
		shop.calls.map(([name]) => name),
		['save', 'unsave'],
	);
});

test('a search says « from » before the price of a product whose sizes do not cost the same', () => {
	const { context } = open_shop();
	context.commera.format = { money: (price, currency) => `${currency} ${price}` };
	const search = context.typeahead();
	const product = { price: 16, currency: 'CHF' };

	assert.equal(search.money(product), 'CHF 16');
	assert.equal(search.money({ ...product, price_from: 'dès {0}' }), 'dès CHF 16');
	assert.equal(search.money({ ...product, price: null }), '');
});

test('the view is kept on the device', () => {
	const shop = open_shop();
	const choice = shop.make('view_choice', 'grid');
	assert.equal(choice.view, 'grid');

	choice.choose_view('list');

	assert.equal(choice.view, 'list');
	assert.equal(shop.dataset.view, 'list');
	assert.equal(shop.localStorage.read('commera_view'), 'list');
});

test('the products seen are kept last first, once each, twelve at most', async () => {
	const twelve = Array.from({ length: 12 }, (_, index) => `product-${index}`);
	const shop = open_shop({
		kept: { commera_seen_products: twelve },
		seen: 'product-3',
	});

	const kept = shop.localStorage.read('commera_seen_products');
	assert.deepEqual(kept.slice(0, 2), ['product-3', 'product-0']);
	assert.equal(kept.length, 12);

	// The page of a product leaves it out of its own row.
	const row = shop.make('seen_products', 4);
	row.$root = { closest: () => null };
	await row.init();
	const [, handles, limit] = plain(shop.calls[0]);
	assert.equal(handles.includes('product-3'), false);
	assert.equal(limit, 4);
});

test('nothing is asked of the server for a device that has seen nothing', async () => {
	const shop = open_shop();
	const row = shop.make('seen_products', 4);
	row.$root = { closest: () => null };
	await row.init();
	await shop.make('search_memory').read_memories();

	assert.deepEqual(plain(shop.calls), []);
	assert.equal(row.cards, '');
});

test('the last searches are three, whatever their capitals and their spaces', () => {
	const shop = open_shop();
	for (const words of ['linge', 'carafe', '  Carafe ', 'x'.repeat(61), ' '])
		shop.context.remember_search(words);
	assert.deepEqual(shop.localStorage.read('commera_searches'), [
		'Carafe',
		'linge',
	]);
	for (const words of ['tablier', 'bougie'])
		shop.context.remember_search(words);
	assert.deepEqual(shop.localStorage.read('commera_searches'), [
		'bougie',
		'tablier',
		'Carafe',
	]);
});

test('a buyer forgets one search, all of them, or what he has seen', async () => {
	const shop = open_shop({
		kept: {
			commera_searches: ['linge', 'carafe'],
			commera_seen_products: ['carafe'],
		},
		api: { seen: () => [{ id: 'CARAFE - Clear' }] },
	});
	const memory = shop.make('search_memory');
	await memory.read_memories();
	assert.deepEqual(plain(memory.searches), ['linge', 'carafe']);
	assert.equal(memory.seen.length, 1);

	memory.forget_search('linge');
	assert.deepEqual(shop.localStorage.read('commera_searches'), ['carafe']);
	memory.forget_searches();
	memory.forget_seen();

	assert.equal(shop.localStorage.read('commera_searches'), null);
	assert.equal(shop.localStorage.read('commera_seen_products'), null);
	assert.ok(shop.get_event('seen-forgotten'));
});

test('a device that keeps nothing, or keeps something else, still shows the shop', async () => {
	const shop = open_shop({
		kept: { commera_searches: { a: 1 }, commera_seen_products: [3, null] },
	});
	await shop.make('search_memory').read_memories();
	assert.deepEqual(plain(shop.calls), []);

	const refuse = () => {
		throw new Error('denied');
	};
	Object.assign(shop.localStorage, { getItem: refuse, setItem: refuse });
	shop.context.remember_search('carafe');
	shop.make('view_choice', 'grid').choose_view('list');
	assert.equal(shop.dataset.view, 'list');
});
