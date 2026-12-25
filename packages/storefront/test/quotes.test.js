// //// Neoffice — added file (no upstream equivalent): a quote asked for, then accepted and paid by the link of its e-mail.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { beforeEach, test } from 'node:test';
import vm from 'node:vm';
import * as quotes from '../quotes.js';

const SCRIPTS = ['storefront.js', 'neo_storefront.js', 'product_cards.js', 'quotes.js'].map(
	(name) =>
		new URL(
			`../../../commera/public/themes/commera_standard/scripts/${name}`,
			import.meta.url,
		),
);
// What the page's code makes lives in its own context: compared as plain data.
const plain = (value) => JSON.parse(JSON.stringify(value));

const COUNTRIES = [
	{ name: 'Switzerland', code: 'CH', isd: '+41' },
	{ name: 'France', code: 'FR', isd: '+33' },
];
const SOAP = {
	line_id: 'L1',
	item_code: 'SOAP',
	qty: 12,
	rate: 40,
	amount: 480,
};
const BENCH = {
	line_id: 'L2',
	item_code: 'BENCH',
	qty: 1,
	on_request: true,
	available: false,
};

function load_page({
	cart,
	ask = async () => ({}),
	accept,
	set_address,
	pay,
} = {}) {
	const components = {};
	const listeners = [];
	const store = {
		status: 'ready',
		cart,
		load() {
			store.loads += 1;
		},
		loads: 0,
	};
	const announced = [];
	const on_window = {};
	const context = {
		addEventListener(name, listener) {
			on_window[name] = [...(on_window[name] ?? []), listener];
		},
		CustomEvent,
		dispatchEvent: ({ type, detail }) => announced.push({ type, detail }),
		Intl,
		Date,
		URL,
		URLSearchParams,
		location: {
			href: 'https://shop.example.test/fr/cart/quote',
			search: '',
			assign() {},
		},
		document: {
			documentElement: { lang: 'fr', dir: 'ltr' },
			body: {},
			querySelector: () => null,
			addEventListener(name, listener) {
				if (name === 'alpine:init') listeners.push(listener);
			},
		},
		Alpine: {
			store: () => store,
			data: (name, make) => {
				components[name] = make;
			},
		},
		setTimeout: (callback) => callback(),
		clearTimeout() {},
		commera: {
			t: (text) => text,
			format: { money: (amount, currency) => `${currency} ${amount}` },
			guest_form: {
				protect: (form, name) => ({
					name,
					send: (post) => post({ token: 'T1' }),
				}),
			},
			quotes: { ask, accept, set_address },
			wholesale: { start_quote_payment: pay },
		},
	};
	vm.createContext(context);
	for (const script of SCRIPTS)
		vm.runInContext(readFileSync(script, 'utf8'), context);
	for (const listener of listeners) listener();
	return {
		components,
		store,
		announced,
		on_window,
		location: context.location,
	};
}

const with_page = (component, refs = {}) =>
	Object.defineProperties(component, {
		$refs: { value: refs },
		$nextTick: { value: (callback) => callback() },
	});

function ask_page(page, options) {
	const { components, store, announced } = load_page(options);
	const form = with_page(
		components.quote_request({
			lines: null,
			form: 'commera:quote',
			person: null,
			phone_countries: COUNTRIES,
			country: 'Switzerland',
			currency: 'CHF',
			max_file_bytes: 10 * 1024 * 1024,
			...page,
		}),
		{ form: {}, sent: { focus() {} } },
	);
	form.init();
	return { form, store, announced };
}

function quote_page(config, options) {
	const { components, on_window, location } = load_page(options);
	const fields = { valid: true, reportValidity: () => fields.valid };
	const form = with_page(
		components.quote_page({
			quote_name: 'Q-1',
			key: 'K1',
			needs_acceptance: true,
			payment_methods: [],
			addresses: [],
			po_no: '',
			summary: { total: 420 },
			currency: 'CHF',
			grand_total: 420,
			default_country: 'Switzerland',
			address_title: 'Auberge Exemple',
			...config,
		}),
		{ typed_address: fields },
	);
	return { form, fields, on_window, location };
}

const accepted = (checkout = {}) => ({
	grand_total: 420,
	needs_acceptance: false,
	summary: { total: 420 },
	checkout: { payment_methods: [{ id: 'Card', title: 'Card' }], ...checkout },
});

beforeEach(() => {
	globalThis.document = { documentElement: { lang: 'fr' } };
});

test('a request leaves with the proof of its page, its file apart', async () => {
	const bodies = [];
	globalThis.fetch = async (_url, { body }) => {
		bodies.push(body);
		return {
			ok: true,
			status: 200,
			json: async () => ({ data: { name: 'Q-1' } }),
		};
	};
	await quotes.ask(
		{ contact: { email: 'a@example.test' }, note: 'Hello' },
		{ token: 'T1' },
	);
	assert.equal(JSON.parse(bodies[0]).token, 'T1');
	await quotes.ask(
		{ note: 'Hello', file: new Blob(['%PDF']) },
		{ token: 'T2' },
	);
	const sent = bodies[1];
	assert.ok(sent instanceof FormData);
	assert.equal(sent.get('token'), 'T2');
	assert.ok(sent.get('file') instanceof Blob);
});

test('the total of a request is silent as soon as one price is for the merchant to give', () => {
	const { form } = ask_page({}, { cart: { lines: [SOAP], currency: 'CHF' } });
	assert.equal(form.total, 480);
	assert.equal(form.count, 12);
	const { form: mixed } = ask_page(
		{},
		{ cart: { lines: [SOAP, BENCH], currency: 'CHF' } },
	);
	assert.equal(mixed.total, null);
	const { form: request } = ask_page(
		{ is_cart: true },
		{ cart: { lines: [SOAP] } },
	);
	assert.equal(request.total, null);
});

test('what is sold by the box is not counted in pieces', () => {
	const words = {
		one: '{0} piece',
		many: '{0} pieces',
		products: '{0} products',
	};
	const boxes = {
		line_id: 'L3',
		item_code: 'WINE',
		title: 'Wine',
		qty: 2,
		sold_by: { unit: 'Box', count: '2 boxes', price: 'per box' },
	};
	const say = (...lines) =>
		ask_page({}, { cart: { lines, currency: 'CHF' } }).form.count_in(words);
	assert.equal(say(BENCH), '1 piece');
	assert.equal(say(SOAP, BENCH), '13 pieces');
	assert.equal(say(SOAP, boxes), '2 products');
	const { form } = ask_page({ lines: [boxes] });
	assert.equal(form.describe(boxes), '2 boxes');
	assert.equal(form.count_in(words), '2 × Wine');
	form.change_quantity(form.lines[0], 1);
	assert.equal(form.count_in(words), '3 × Wine');
});

test('a line the buyer unticked in the cart is not asked for', () => {
	const { form } = ask_page(
		{},
		{ cart: { lines: [SOAP, { ...SOAP, line_id: 'L3', selected: false }] } },
	);
	assert.deepEqual(plain(form.asked.map((line) => line.line_id)), ['L1']);
});

test('a visitor gives a phone in the form of his country, or in full', () => {
	const { form } = ask_page({}, { cart: { lines: [SOAP] } });
	form.form.phone = '079 555 01 02';
	assert.equal(form.full_phone, '+41 795550102');
	form.phone_country = 'FR';
	assert.equal(form.full_phone, '+33 795550102');
	form.form.phone = '0033 6 12 34 56 78';
	assert.equal(form.full_phone, '+33 6 12 34 56 78');
	form.form.phone = ' ';
	assert.equal(form.full_phone, '');
});

test('one product asked for alone leaves with its quantity, and the cart stays', async () => {
	const asked = [];
	const { form, store } = ask_page(
		{
			lines: [{ item_code: 'SOAP', qty: 1, rate: 40, amount: 40 }],
			source: 'Product',
		},
		{
			ask: async (answers, proof) => {
				asked.push({ answers, proof });
				return { name: 'Q-1', display_id: 'DV-1', email: 'a@example.test' };
			},
		},
	);
	form.change_quantity(form.lines[0], -1);
	assert.equal(form.lines[0].qty, 1);
	form.change_quantity(form.lines[0], 1);
	assert.equal(form.lines[0].amount, 80);
	Object.assign(form.form, {
		full_name: 'Lou Berger',
		email: 'a@example.test',
		note: '  ',
	});
	await form.send();
	const [{ answers, proof }] = plain(asked);
	assert.deepEqual(answers.lines, [{ item_code: 'SOAP', qty: 2 }]);
	assert.equal(answers.note, undefined);
	assert.equal(answers.contact.full_name, 'Lou Berger');
	assert.deepEqual(proof, { token: 'T1' });
	assert.equal(form.sent.display_id, 'DV-1');
	assert.equal(store.loads, 0);
});

test('a request refused stays on the page with what was typed', async () => {
	const { form } = ask_page(
		{},
		{
			cart: { lines: [SOAP] },
			ask: async () => {
				throw new Error('Please give your name.');
			},
		},
	);
	form.form.note = 'For the terrace';
	await form.send();
	assert.equal(form.sent, null);
	assert.equal(form.error, 'Please give your name.');
	assert.equal(form.form.note, 'For the terrace');
	assert.equal(form.busy, false);
});

test('a file that replaces the one the shop refused takes the refusal away', async () => {
	const { form } = ask_page(
		{},
		{
			cart: { lines: [SOAP] },
			ask: async () => {
				throw new Error('This file cannot be sent.');
			},
		},
	);
	const pick = (name) =>
		form.pick_file({ target: { files: [{ name, size: 10 }], value: 'x' } });
	pick('plan.exe');
	await form.send();
	assert.equal(form.error, 'This file cannot be sent.');
	pick('plan.pdf');
	assert.equal(form.error, '');
});

test('once the cart was asked about, the header of the page counts it again', async () => {
	const { form, store, announced } = ask_page(
		{},
		{ cart: { lines: [SOAP], total_quantity: 12 } },
	);
	store.load = async () => {
		store.cart = { lines: [], total_quantity: 0 };
	};
	await form.send();
	await new Promise(setImmediate);
	assert.deepEqual(plain(announced), [
		{ type: 'commera:cart-updated', detail: { lines: [], total_quantity: 0 } },
	]);
});

test('a file over the limit is refused before it leaves', () => {
	const { form } = ask_page({}, { cart: { lines: [SOAP] } });
	form.pick_file({
		target: {
			files: [{ name: 'plan.pdf', size: 11 * 1024 * 1024 }],
			value: 'x',
		},
	});
	assert.equal(form.file, null);
	assert.match(form.file_error, /10 MB/);
	form.pick_file({
		target: { files: [{ name: 'plan.pdf', size: 1024 }], value: 'x' },
	});
	assert.equal(form.file.name, 'plan.pdf');
	assert.equal(form.file_error, '');
});

test('accepting comes before the payment, and carries the key of the link', async () => {
	const calls = [];
	const { form } = quote_page(
		{},
		{
			accept: async (...args) => {
				calls.push(['accept', ...args]);
				return accepted({
					needs_address: true,
					types_address: true,
					payment_methods: [{ id: 'Card' }, { id: 'Bank' }],
				});
			},
			pay: async (data) => {
				calls.push(['pay', data]);
				return {};
			},
		},
	);
	await form.accept_and_pay();
	assert.deepEqual(plain(calls), [['accept', 'Q-1', 'K1']]);
	assert.equal(form.opened, true);
	assert.equal(form.asks_address, true);
	assert.equal(form.shipping.company, 'Auberge Exemple');
});

test('an acceptance that fails opens no payment', async () => {
	const paid = [];
	const { form } = quote_page(
		{},
		{
			accept: async () => {
				throw new Error('This quote has expired.');
			},
			pay: async (data) => paid.push(data),
		},
	);
	await form.accept_and_pay();
	assert.equal(form.opened, false);
	assert.equal(form.error, 'This quote has expired.');
	assert.equal(paid.length, 0);
});

test('the first press never pays: what the buyer has not read yet is shown first', async () => {
	const paid = [];
	const { form } = quote_page(
		{},
		{
			accept: async () => ({
				...accepted({ types_address: true }),
				shipping_address: { lines: ['Rue du Midi 10', '1003 Lausanne'] },
				summary: { total: 420, method_fees: { Card: { total: 432 } } },
			}),
			pay: async (data) => {
				paid.push(plain(data));
				return {};
			},
		},
	);
	await form.accept_and_pay();
	assert.equal(paid.length, 0); // an address, and a surcharge, neither of them on the page before
	assert.equal(form.opened, true);
	assert.deepEqual(plain(form.quoted_address), [
		'Rue du Midi 10',
		'1003 Lausanne',
	]);
	assert.equal(form.payable_total, 432);
	await form.accept_and_pay();
	assert.equal(paid.length, 1);
	assert.equal(paid[0].payment_mode, 'Card');
	assert.equal(paid[0].expected_total, 432);
	assert.equal(paid[0].key, 'K1');
});

test('the address typed by the link is given before the payment, the same one for the invoice unless told otherwise', async () => {
	const given = [];
	const paid = [];
	const { form, fields } = quote_page(
		{
			needs_acceptance: false,
			needs_address: true,
			types_address: true,
			payment_methods: [{ id: 'Card' }],
		},
		{
			set_address: async (data) => {
				given.push(plain(data));
				return {
					...accepted({ types_address: true }),
					shipping_address: { lines: ['Rue du Midi 10', '1003 Lausanne'] },
				};
			},
			pay: async (data) => {
				paid.push(data);
				return {};
			},
		},
	);
	await form.accept_and_pay();
	assert.equal(given.length, 0);
	fields.valid = false;
	await form.accept_and_pay();
	assert.equal(given.length + paid.length, 0);
	fields.valid = true;
	Object.assign(form.shipping, {
		address_line1: 'Rue du Midi',
		house_number: '10',
		city: 'Lausanne',
	});
	await form.accept_and_pay();
	assert.equal(given[0].key, 'K1');
	assert.equal(given[0].address.city, 'Lausanne');
	assert.equal('billing_address' in given[0], false);
	assert.equal(paid.length, 0); // « Continue » is not « Pay »
	await form.accept_and_pay();
	assert.equal(paid.length, 1);
	assert.deepEqual(plain(form.quoted_address), [
		'Rue du Midi 10',
		'1003 Lausanne',
	]);
});

test('an address the quote was not made for is kept: nothing is paid, and another may be typed', async () => {
	const paid = [];
	const asked = ['Lou Berger', 'Rue de Lyon 4', '75012 Paris', 'France'];
	const { form } = quote_page(
		{
			needs_acceptance: false,
			needs_address: true,
			types_address: true,
			payment_methods: [{ id: 'Card' }],
		},
		{
			set_address: async () =>
				accepted({
					needs_address: true,
					types_address: true,
					asked_address: asked,
				}),
			pay: async (data) => paid.push(data),
		},
	);
	form.opened = true;
	await form.accept_and_pay();
	assert.deepEqual(plain(form.asked_address), asked);
	assert.equal(form.waits, true);
	assert.equal(form.asks_address, false);
	assert.equal(form.error, '');
	form.use_another_address();
	assert.equal(form.asks_address, true);
	assert.equal(paid.length, 0);
});

test('a saved address the quote was not made for is given to the shop instead of paid', async () => {
	const given = [];
	const { form } = quote_page(
		{
			key: null,
			needs_acceptance: false,
			needs_address: true,
			types_address: false,
			payment_methods: [{ id: 'Card' }],
			addresses: [{ name: 'ADDR-1', label: 'Rue de Lyon 4, 75012 Paris' }],
		},
		{
			set_address: async (data) => {
				given.push(plain(data));
				return accepted({
					needs_address: true,
					asked_address: ['Rue de Lyon 4', '75012 Paris'],
				});
			},
			pay: async () => {
				throw Object.assign(new Error('Ask the store for a revised quote.'), {
					exc_type: 'QuoteTermsError',
				});
			},
		},
	);
	form.opened = true;
	form.payment_method = 'Card';
	await form.accept_and_pay();
	assert.deepEqual(given, [{ quote_name: 'Q-1', saved_address: 'ADDR-1' }]);
	assert.equal(form.waits, true);
	assert.equal(form.error, '');
});

test('a customer changes the address of their quote before they pay', async () => {
	const calls = [];
	const { form } = quote_page(
		{
			needs_acceptance: false,
			key: undefined,
			addresses: [
				{ name: 'Home', label: '1 Home Road' },
				{ name: 'Office', label: '2 Office Road' },
			],
			quoted_address: ['1 Home Road'],
			quoted_address_name: 'Home',
			can_change: true,
			has_billing: true,
			has_shipping: true,
			payment_methods: [{ id: 'Card' }],
		},
		{
			set_address: async (data) => {
				calls.push(['set_address', data]);
				return {
					...accepted({
						payment_methods: [{ id: 'Card' }],
						saved_addresses: form.addresses,
					}),
					shipping_address: { name: 'Office', lines: ['2 Office Road'] },
				};
			},
			pay: async (data) => {
				calls.push(['pay', data]);
				return {};
			},
		},
	);
	await form.accept_and_pay();
	assert.equal(form.can_change, true);
	form.change_address();
	form.keep_address();
	assert.equal(form.gives_address, false);
	form.change_address();
	assert.equal(form.gives_address, true);
	assert.equal(form.selected_address, 'Office');
	form.adding_address = true;
	assert.equal(form.is_held, true, 'the new address is not saved yet');
	form.adding_address = false;
	assert.equal(form.is_held, false);

	await form.accept_and_pay();
	assert.deepEqual(plain(calls), [
		['set_address', { quote_name: 'Q-1', saved_address: 'Office' }],
	]);
	assert.equal(form.gives_address, false);
	assert.deepEqual(plain(form.quoted_address), ['2 Office Road']);

	await form.accept_and_pay();
	assert.equal(calls.length, 2);
	assert.equal(calls[1][0], 'pay');
	assert.equal(calls[1][1].shipping_address, undefined);
});

test('the address typed by the link is left as it was when they give up changing it', () => {
	const { form } = quote_page(
		{
			needs_acceptance: false,
			types_address: true,
			can_change: true,
			quoted_address: ['1 Home Road'],
			asked_address: ['2 Abroad Road'],
		},
		{},
	);
	form.change_address();
	assert.equal(form.asks_address, true);
	form.keep_address();
	assert.equal(form.asks_address, false);
	assert.deepEqual(plain(form.asked_address), ['2 Abroad Road']);
});

test('the button of an open payment waits for an address, then for a way to pay', () => {
	const saved = { needs_acceptance: false, needs_address: true };
	const { form } = quote_page(saved, {});
	assert.equal(form.is_held, false, 'nothing asked for before the first press');
	form.opened = true;
	assert.equal(form.is_held, true);
	Object.assign(form, { adding_address: false, selected_address: 'Home' });
	assert.equal(form.is_held, true, 'no method');
	form.payment_methods = [{ id: 'Card' }];
	assert.equal(form.is_held, false);
});

test('the page of a quote restored by the back button is read again', () => {
	const { form, on_window, location } = quote_page({}, {});
	let reloads = 0;
	location.reload = () => {
		reloads += 1;
	};
	form.init();
	for (const persisted of [false, true])
		for (const listener of on_window.pageshow ?? []) listener({ persisted });
	assert.equal(reloads, 1);
});

test('the page of a quote whose address was asked for opens on it', () => {
	const { form } = quote_page({
		needs_acceptance: false,
		needs_address: true,
		types_address: true,
		asked_address: ['Rue de Lyon 4'],
	});
	assert.equal(form.opened, true);
	assert.equal(form.waits, true);
});

test('an address the shop refuses stops there: nothing is paid', async () => {
	const paid = [];
	const { form } = quote_page(
		{
			needs_acceptance: false,
			needs_address: true,
			types_address: true,
			payment_methods: [{ id: 'Card' }],
		},
		{
			set_address: async () => {
				throw new Error('We do not deliver there.');
			},
			pay: async (data) => paid.push(data),
		},
	);
	form.opened = true;
	form.payment_method = 'Card';
	await form.accept_and_pay();
	assert.equal(form.error, 'We do not deliver there.');
	assert.equal(form.field_error, 'address');
	assert.equal(paid.length, 0);
});

test('the total that decides whether anything is due is the one of the accepted quote', async () => {
	const { form } = quote_page(
		{ no_payment_due: true, grand_total: 0, summary: {} },
		{
			accept: async () =>
				accepted({ payment_methods: [{ id: 'Card' }, { id: 'Bank' }] }),
			pay: async () => ({}),
		},
	);
	await form.accept_and_pay();
	assert.equal(form.no_payment_due, false);
	assert.equal(form.payable_total, 420);
});

test('cash on delivery shows its fee before the order is placed', async () => {
	const paid = [];
	const { form } = quote_page(
		{},
		{
			accept: async () => ({
				...accepted({ payment_methods: [{ id: 'COD', is_cod: true }] }),
				summary: {
					total: 420,
					cash_on_delivery: { total: 428, cod_charge: 8 },
				},
			}),
			pay: async (data) => {
				paid.push(data);
				return {};
			},
		},
	);
	await form.accept_and_pay();
	assert.equal(paid.length, 0);
	assert.equal(form.payable_total, 428);
	await form.accept_and_pay();
	assert.equal(paid[0].expected_total, 428);
});
