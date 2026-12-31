// //// Neoffice — added file (no upstream equivalent). Payrexx's own page, framed in the checkout.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);
const PAGE = 'https://shop.payrexx.test/?payment=1';
const PAID = 'https://shop.test/account/orders/confirmation?reference_id=GPR-1';

function make_checkout({ on_a_phone = false, returns_to = PAID } = {}) {
	const seen = { asked: [], went: [], scripts: [], heard: null };
	const page = {
		commera: {
			checkout: {
				async start_payment(input) {
					seen.asked.push(input);
					return {
						action: 'embed',
						redirect_url: PAGE,
						embed: { provider: 'payrexx', mode: 'page', returns_to },
					};
				},
			},
			cart: { get: async () => ({}) },
		},
		URL,
		AbortController,
		addEventListener(event, told, { signal } = {}) {
			if (event !== 'message') return;
			seen.heard = told;
			signal?.addEventListener('abort', () => {
				if (seen.heard === told) seen.heard = null;
			});
		},
		matchMedia: (query) => ({
			matches: on_a_phone && query === '(pointer: coarse)',
		}),
		sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
		location: {
			origin: 'https://shop.test',
			href: 'https://shop.test/cart/checkout',
			assign: (address) => seen.went.push(address),
		},
		document: {
			addEventListener() {},
			createElement(name) {
				return {
					name,
					style: {},
					addEventListener(event, told) {
						this[event] = told;
					},
				};
			},
			head: { append: (element) => seen.scripts.push(element) },
		},
	};
	vm.createContext(page);
	for (const name of ['storefront.js', 'neo_storefront.js']) {
		vm.runInContext(readFileSync(new URL(name, SCRIPT), 'utf8'), page);
	}
	const form = page.checkout({
		saved_addresses: [],
		saved_countries: {},
		country: 'Switzerland',
		phone_countries: [],
		default_address_format: {},
	});
	const frame = {
		dataset: { unreadable: 'unreadable', title: 'Paiement' },
		style: {},
		children: [],
		replaceChildren(...children) {
			this.children = children;
		},
	};
	form.$refs = { payment_frame: frame };
	form.$nextTick = async () => {};
	form.$store = { cart: { has_unavailable: false } };
	form.state = { version: 1, currency: 'CHF', summary: { total: 47 } };
	form.payment_method = 'Payrexx';
	form.payment_methods = [{ id: 'Payrexx' }];
	for (const name of [
		'needs_shipping_option',
		'delivery_unavailable',
		'needs_payment_method',
		'no_payment_due',
	]) {
		Object.defineProperty(form, name, { value: false });
	}
	Object.defineProperty(form, 'total', { value: 47 });
	form.save_po_number = async () => {};
	form.queue = (work) => work();
	return { form, frame, seen };
}

const land_on = (sheet, address) => {
	sheet.contentWindow = {
		told: [],
		postMessage(...message) {
			this.told.push(message);
		},
		get location() {
			if (address.startsWith('https://shop.test')) return { href: address };
			throw new Error('SecurityError');
		},
	};
	sheet.load();
};

test("the buyer types the card in Payrexx's page without leaving the checkout", async () => {
	const { form, frame, seen } = make_checkout();

	await form.pay();

	assert.equal(seen.asked[0].draws_payment_form, true);
	const [sheet] = frame.children;
	assert.equal(sheet.name, 'iframe');
	assert.equal(sheet.src, `${PAGE}&appview=1`);
	assert.equal(sheet.allow, 'payment');
	assert.equal(sheet.title, 'Paiement');
	assert.deepEqual(seen.went, []);
	assert.deepEqual(seen.scripts, []);
	assert.equal(form.payment_page, PAGE); // what the link under the frame opens
	assert.equal(form.busy, false);
});

test('once paid or refused, the whole window follows the frame back to the shop', async () => {
	const { form, frame, seen } = make_checkout();
	await form.pay();
	const [sheet] = frame.children;

	land_on(sheet, PAGE); // Payrexx's own pages, 3-D Secure among them, are not ours to read
	assert.deepEqual(seen.went, []);
	land_on(sheet, PAID);
	assert.deepEqual(seen.went, [PAID]);
});

const says = (seen, sheet, told, given = {}) =>
	seen.heard?.({
		source: sheet.contentWindow,
		origin: 'https://shop.payrexx.test',
		data: JSON.stringify({ payrexx: told }),
		...given,
	});

test("Payrexx's page is told who frames it each time it loads, and takes the height it asks for", async () => {
	const { form, frame, seen } = make_checkout();
	await form.pay();
	const [sheet] = frame.children;

	land_on(sheet, PAGE);

	const [[message, target]] = sheet.contentWindow.told;
	assert.equal(JSON.parse(message).origin, 'https://shop.test');
	assert.equal(target, 'https://shop.payrexx.test');
	says(seen, sheet, { height: '612px' });
	assert.equal(sheet.style.height, '622px');
});

test('a payment made in the frame leads to the order once Payrexx has said so', async () => {
	const { form, frame, seen } = make_checkout();
	await form.pay();
	const [sheet] = frame.children;
	land_on(sheet, PAGE);

	says(seen, sheet, { transaction: { status: 'confirmed' } });
	assert.deepEqual(seen.went, []);
	says(seen, sheet, { closeModal: 'https://elsewhere.test/' });

	assert.deepEqual(seen.went, [PAID]);
});

test('a buyer who paid goes to the order, whichever way the page is left', async () => {
	const { form, frame, seen } = make_checkout();
	await form.pay();
	const [sheet] = frame.children;
	land_on(sheet, PAGE);
	says(seen, sheet, { transaction: { status: 'confirmed' } });

	form.close_payment_form(); // our own « another method », or a cart that changed

	assert.deepEqual(seen.went, [PAID]);
});

test('a payment refused in the frame gives the methods back', async () => {
	const { form, frame, seen } = make_checkout();
	await form.pay();
	const [sheet] = frame.children;
	land_on(sheet, PAGE);

	says(seen, sheet, { transaction: { status: 'waiting' } });
	says(seen, sheet, { transaction: { status: 'DECLINED' } });
	says(seen, sheet, { closeModal: PAID });

	assert.deepEqual(seen.went, []);
	assert.equal(form.payment_form, null);
});

test("the cross of Payrexx's page gives the methods back, nothing paid", async () => {
	const { form, frame, seen } = make_checkout();
	await form.pay();
	const [sheet] = frame.children;
	land_on(sheet, PAGE);

	says(seen, sheet, { closeModal: PAID });

	assert.deepEqual(seen.went, []);
	assert.equal(form.payment_form, null);
	assert.deepEqual(frame.children, []);
	assert.equal(seen.heard, null, 'nobody listens any more');
});

test('what another page says is not listened to', async () => {
	const { form, frame, seen } = make_checkout();
	await form.pay();
	const [sheet] = frame.children;
	land_on(sheet, PAGE);

	says(seen, sheet, { closeModal: '' }, { origin: 'https://elsewhere.test' });
	says(seen, sheet, { closeModal: '' }, { source: {} });
	says(seen, sheet, { closeModal: '' }, { data: 'not json' });

	assert.equal(frame.children.length, 1);
	assert.deepEqual(seen.went, []);
});

test('a phone goes to the page itself: TWINT opens its app from there, never from a frame', async () => {
	const { form, frame, seen } = make_checkout({ on_a_phone: true });

	await form.pay();

	assert.deepEqual(seen.went, [PAGE]);
	assert.deepEqual(frame.children, []);
	assert.equal(form.payment_form, null);
});

test('a shop open on another of its addresses goes to the page itself: nobody could follow the frame back', async () => {
	const { form, frame, seen } = make_checkout({
		returns_to: PAID.replace('shop.test', 'shop.test.example'),
	});

	await form.pay();

	assert.deepEqual(seen.went, [PAGE]);
	assert.deepEqual(frame.children, []);
});

test('another method can be chosen: the page goes away with its address', async () => {
	const { form, frame } = make_checkout();
	await form.pay();

	form.close_payment_form();

	assert.deepEqual(frame.children, []);
	assert.equal(form.payment_form, null);
	assert.equal(form.payment_page, null);
});
