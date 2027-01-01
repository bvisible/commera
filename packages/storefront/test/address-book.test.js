// //// Neoffice — added file (no upstream equivalent)
// The account address book asks before it deletes, and the checkout starts on the preferred addresses.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const STARTER_SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);

const HOME = { name: 'ADDR-HOME', address_title: 'Home' };
const WORK = { name: 'ADDR-WORK', address_title: 'Work' };

// The page the script runs in: its `commera` client records what the book asks the server.
function load_page() {
	const components = {};
	const listeners = {};
	const asked = [];
	const context = {
		addEventListener() {},
		document: {
			addEventListener(name, listener) {
				listeners[name] = listener;
			},
		},
		Alpine: {
			store() {},
			data(name, component) {
				components[name] = component;
			},
		},
		commera: {
			account: {
				async delete_address(name) {
					asked.push(name);
				},
				async list_addresses() {
					return [];
				},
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
	return { context, components, asked };
}

function make_book(addresses = [HOME, WORK]) {
	const page = load_page();
	return {
		...page,
		book: page.components.address_book(addresses, null, 'Switzerland'),
	};
}

test('asking to delete an address deletes nothing and names the address to confirm', () => {
	const { book, asked } = make_book();
	assert.equal(book.confirming_delete, null);
	book.ask_remove(HOME);
	assert.equal(book.confirming_delete, 'ADDR-HOME');
	assert.deepEqual(asked, []);
	assert.equal(book.addresses.length, 2);
});

test('the question is for one address at a time', () => {
	const { book } = make_book();
	book.ask_remove(HOME);
	book.ask_remove(WORK);
	assert.equal(book.confirming_delete, 'ADDR-WORK');
});

test('keeping the address closes the question and deletes nothing', () => {
	const { book, asked } = make_book();
	book.ask_remove(HOME);
	book.cancel_remove();
	assert.equal(book.confirming_delete, null);
	assert.deepEqual(asked, []);
});

test('confirming deletes that address, drops it from the list and closes the question', async () => {
	const { book, asked } = make_book();
	book.ask_remove(HOME);
	await book.remove(HOME);
	assert.deepEqual(asked, ['ADDR-HOME']);
	assert.deepEqual(
		book.addresses.map((address) => address.name),
		['ADDR-WORK'],
	);
	assert.equal(book.confirming_delete, null);
});

test('opening the form closes a question left open', () => {
	const { book } = make_book();
	book.ask_remove(HOME);
	book.edit(WORK);
	assert.equal(book.confirming_delete, null);
});

const CHECKOUT = {
	saved_addresses: ['ADDR-A', 'ADDR-B', 'ADDR-C'],
	saved_countries: {},
	country: 'Switzerland',
	is_guest: false,
	pickup_titles: {},
	market_switches: { countries: {}, markets: {} },
	phone_countries: [],
	default_address_format: {
		states: [],
		state_label: 'State',
		postcode_label: 'Postcode',
	},
};

test('the checkout starts on the preferred delivery and billing addresses when the shop gives them', () => {
	const { context } = load_page();
	const form = context.checkout({
		...CHECKOUT,
		preferred: { shipping: 'ADDR-C', billing: 'ADDR-B' },
	});
	assert.deepEqual(
		{ ...form.choices },
		{ shipping: 'ADDR-C', billing: 'ADDR-B' },
	);
});

test('the checkout starts on the first saved address when none is preferred or the shop gives none', () => {
	const { context } = load_page();
	for (const preferred of [
		undefined,
		null,
		{ shipping: null, billing: null },
	]) {
		const form = context.checkout({ ...CHECKOUT, preferred });
		assert.deepEqual(
			{ ...form.choices },
			{ shipping: 'ADDR-A', billing: 'ADDR-A' },
		);
	}
	const empty = context.checkout({
		...CHECKOUT,
		saved_addresses: [],
		preferred: null,
	});
	assert.deepEqual({ ...empty.choices }, { shipping: 'new', billing: 'new' });
});

test('a preferred address the shopper no longer has is ignored', () => {
	const { context } = load_page();
	const form = context.checkout({
		...CHECKOUT,
		preferred: { shipping: 'ADDR-GONE', billing: 'ADDR-B' },
	});
	assert.deepEqual(
		{ ...form.choices },
		{ shipping: 'ADDR-A', billing: 'ADDR-B' },
	);
});
