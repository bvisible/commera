// //// Neoffice — added file (no upstream equivalent). The discount code of a link, in the browser: the server puts it on
// the cart as it draws the page and hands over the one it refused (referral_links.py); upstream's page sends it itself.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const root = new URL('../../../commera/', import.meta.url);
const read = (path) => readFileSync(new URL(path, root), 'utf8');
const STARTER = 'public/themes/commera_standard/scripts/storefront.js';

async function open_link(address, { refused, folded } = {}) {
	const sent = [];
	const context = {
		URL,
		addEventListener() {},
		document: { addEventListener() {} },
		location: { href: address },
		history: {
			state: { step: 1 },
			replaceState(state, title, url) {
				context.location.href = String(url);
			},
		},
		commera: {
			cart: { apply_discount: async (code) => sent.push(code) },
		},
	};
	vm.createContext(context);
	vm.runInContext(read(STARTER), context);
	vm.runInContext(
		read(STARTER.replace('storefront.js', 'neo_storefront.js')),
		context,
	);
	const summary = context.order_summary(refused);
	summary.$store = { cart: { cart: null } };
	if (folded) summary.summary_open = false; // the checkout's, on a phone
	await summary.init();
	return { summary, sent, address: () => context.location.href };
}

test('a refused link code says why, whatever name the link gives it', async () => {
	const refused = { code: 'summer10', reason: 'SUMMER10 is not valid.' };
	for (const name of ['coupon', 'cc', 'discount']) {
		const page = await open_link(
			`https://shop.test/cart?${name}=summer10&utm_source=ig`,
			{ refused },
		);

		assert.equal(page.summary.error, 'SUMMER10 is not valid.');
		assert.equal(page.summary.code, 'summer10');
		assert.deepEqual(page.sent, []);
		// A reload would ask, and say it, a second time.
		assert.equal(page.address(), 'https://shop.test/cart?utm_source=ig');
	}
});

test('a refused code kept from another page says why too', async () => {
	const page = await open_link('https://shop.test/cart', {
		refused: { code: 'summer10', reason: 'SUMMER10 is not valid.' },
	});

	assert.equal(page.summary.error, 'SUMMER10 is not valid.');
	assert.deepEqual(page.sent, []);
});

test('the reason goes as soon as the shopper tries another code', async () => {
	const { summary, sent } = await open_link(
		'https://shop.test/cart?cc=summer10',
		{
			refused: { code: 'summer10', reason: 'SUMMER10 is not valid.' },
		},
	);

	assert.equal(summary.error, 'SUMMER10 is not valid.');
	summary.code = 'WINTER10';
	await summary.apply_code();

	assert.deepEqual(sent, ['WINTER10']);
	assert.equal(summary.error, '');
	assert.equal(summary.busy, false);
});

test('the folded summary of the checkout opens on a refused link code, and only then', async () => {
	const refused = { code: 'summer10', reason: 'SUMMER10 is not valid.' };
	const address = 'https://shop.test/cart/checkout?coupon=summer10';

	const told = await open_link(address, { refused, folded: true });
	assert.equal(told.summary.summary_open, true);
	const silent = await open_link(address, { folded: true });
	assert.equal(silent.summary.summary_open, false);
});

test('a cart link discount code is not sent by the page, and leaves the address bar', async () => {
	const page = await open_link(
		'https://shop.test/cart/checkout?discount=SUMMER10&utm_source=ig',
		{ refused: null },
	);

	assert.deepEqual(page.sent, []);
	assert.equal(page.summary.error, '');
	assert.equal(page.summary.code, '');
	assert.equal(page.address(), 'https://shop.test/cart/checkout?utm_source=ig');
});

test('the older theme says why a link code is refused, and takes it off the address', () => {
	for (const page of ['cart', 'checkout']) {
		const body = read(`templates/partials/${page}/body.html`);
		assert.match(body, /{% include "templates\/includes\/link-code.html" %}/);
		assert.doesNotMatch(body, /apply_discount_code/);
	}
	const partial = read('templates/includes/link-code.html');
	for (const [query, refused, toasts] of [
		['coupon=summer10&', { reason: 'Not valid.' }, ['Not valid.']],
		['cc=summer10&', { reason: 'Not valid.' }, ['Not valid.']],
		['discount=summer10&', { reason: 'Not valid.' }, ['Not valid.']],
		['', { reason: 'Not valid.' }, ['Not valid.']],
		['discount=summer10&', null, []],
	]) {
		const said = [];
		const addresses = [];
		const script = partial
			.split('<script>')[1]
			.split('</script>')[0]
			.replace(
				'{{ get_link_code_refusal() | tojson }}',
				JSON.stringify(refused),
			);

		vm.runInNewContext(script, {
			URL,
			history: {
				state: null,
				replaceState: (_state, _title, url) => addresses.push(String(url)),
			},
			window: {
				location: { href: `https://shop.test/cart?${query}utm_source=ig` },
			},
			toast: (message, { type }) => said.push([message, type]),
		});

		assert.deepEqual(
			said,
			toasts.map((message) => [message, 'danger']),
		);
		assert.deepEqual(
			addresses,
			query ? ['https://shop.test/cart?utm_source=ig'] : [],
		);
	}
});
