import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
//// Neoffice — added file (no upstream equivalent): the page that pays an invoice of the account.
import { test } from 'node:test';
import vm from 'node:vm';

const read = (path) =>
	readFileSync(new URL(`../../../commera/${path}`, import.meta.url), 'utf8');
const SCRIPT = ['storefront.js', 'neo_storefront.js']
	.map((name) => read(`public/themes/commera_standard/scripts/${name}`))
	.join('\n');
const METHODS = [
	{ id: 'Wallee', title: 'Wallee' },
	{ id: 'TWINT', title: 'TWINT' },
];
const owed = (due, methods = METHODS) => ({
	name: 'INV-1',
	currency: 'CHF',
	due,
	paid: 0,
	is_payable: due > 0,
	payment_methods: due > 0 ? methods : [],
});

function open_page({
	invoice = owed(120),
	reference_id = null,
	answers = [],
	start,
} = {}) {
	const seen = { started: [], asked: [], went: [], waits: [] };
	const page = {
		commera: {
			format: { money: (amount, currency) => `${currency} ${amount}` },
			invoices: {
				async start_payment(input) {
					seen.started.push(input);
					return start
						? start(input)
						: { action: 'redirect', redirect_url: 'https://pay.test/1' };
				},
				async get_payment(name, reference) {
					seen.asked.push([name, reference]);
					const answer = answers.shift();
					if (answer instanceof Error) throw answer;
					return answer;
				},
				async get() {
					return page.now;
				},
			},
		},
		now: invoice,
		addEventListener() {},
		document: { addEventListener() {}, querySelector: () => null },
		sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
		location: { assign: (address) => seen.went.push(address) },
		setTimeout: (done) => seen.waits.push(done),
		clearTimeout: () => {},
	};
	vm.createContext(page);
	vm.runInContext(SCRIPT, page);
	const form = page.invoice_payment({
		invoice,
		reference_id,
		provider_buttons: {},
	});
	form.$refs = {
		payment_frame: {
			replaceChildren() {},
			style: {},
			dataset: { unreadable: 'unreadable' },
		},
	};
	form.$watch = () => {};
	form.$nextTick = async () => {};
	form.$dispatch = () => {};
	return { form, seen, page };
}

const failure = (message, more = {}) => Object.assign(new Error(message), more);

test('the page asks for what is left on the invoice, whatever the cart holds', async () => {
	const { form, seen } = open_page();
	await form.init();
	assert.equal(form.status, 'ready');
	assert.equal(form.total, 120);
	assert.equal(form.money(form.total), 'CHF 120');
	assert.equal(form.needs_payment_method, true);

	form.payment_method = 'Wallee';
	await form.pay();

	const [input] = seen.started;
	assert.deepEqual(
		{ ...input },
		{
			name: 'INV-1',
			payment_method: 'Wallee',
			expected_total: 120,
			draws_payment_form: true,
		},
	);
	assert.deepEqual(seen.went, ['https://pay.test/1']);
});

test('the only method is chosen at once', async () => {
	const { form } = open_page({ invoice: owed(120, [METHODS[0]]) });
	await form.init();
	assert.equal(form.payment_method, 'Wallee');
});

test('an amount that changed is told, and the page shows the new one', async () => {
	const { form, page } = open_page({
		start() {
			page.now = owed(20);
			throw failure('CHF 20 is now left to pay', {
				exc_type: 'CheckoutPriceChangedError',
			});
		},
	});
	await form.init();
	form.payment_method = 'Wallee';
	await form.pay();

	assert.equal(form.error, 'CHF 20 is now left to pay');
	assert.equal(form.total, 20);
	assert.equal(form.busy, false);
});

test('a payment read as received closes the page; nothing more can be paid', async () => {
	const { form, seen } = open_page({
		reference_id: 'GPR-1',
		answers: [{ status: 'paid', invoice: owed(0) }],
	});
	assert.equal(form.status, 'checking');
	await form.init();

	assert.deepEqual(seen.asked, [['INV-1', 'GPR-1']]);
	assert.equal(form.status, 'paid');
	assert.equal(form.invoice.is_payable, false);
	assert.equal(seen.waits.length, 0);
});

test('a payment that is not known yet is asked again, a lost connection too', async () => {
	const { form, seen } = open_page({
		reference_id: 'GPR-1',
		answers: [
			{ status: 'pending', invoice: owed(120) },
			failure('offline', { status: 0 }),
			{ status: 'paid', invoice: owed(0) },
		],
	});
	await form.init();
	assert.equal(form.status, 'pending');
	await seen.waits.shift()();
	assert.equal(form.status, 'pending');
	await seen.waits.shift()();
	assert.equal(form.status, 'paid');
});

test('the page stops asking after a while, and asks again on a click', async () => {
	const pending = { status: 'pending', invoice: owed(120) };
	const { form, seen } = open_page({
		reference_id: 'GPR-1',
		answers: Array.from({ length: 40 }, () => pending),
	});
	await form.init();
	while (seen.waits.length) await seen.waits.shift()();
	assert.equal(form.is_still_polling, false);
	const asked = seen.asked.length;
	await form.check_again();
	assert.equal(seen.asked.length, asked + 1);
	assert.equal(form.is_still_polling, true);
});

test('a payment left before the end says so and lets another method be chosen', async () => {
	const { form } = open_page({
		reference_id: 'GPR-1',
		answers: [{ status: 'failed', invoice: owed(120) }],
	});
	await form.init();
	assert.equal(form.status, 'ready');
	assert.equal(form.not_completed, true);
	form.payment_method = 'Wallee';
	await form.pay();
	assert.equal(form.not_completed, false);
});

test('money booked elsewhere, or not booked yet, never asks for another payment', async () => {
	for (const status of ['advance', 'unbooked', 'refunded']) {
		const { form } = open_page({
			reference_id: 'GPR-1',
			answers: [{ status, invoice: owed(120) }],
		});
		await form.init();
		assert.equal(form.status, status);
	}
});

test('money that arrives after another method was asked for takes the page back; a refusal does not', async () => {
	for (const [status, shown] of [
		['paid', 'paid'],
		['failed', 'ready'],
		['pending', 'ready'],
	]) {
		const { form, seen } = open_page({
			reference_id: 'GPR-1',
			answers: [
				{ status: 'pending', invoice: owed(120) },
				{ status, invoice: owed(status === 'paid' ? 0 : 120) },
			],
		});
		await form.init();
		const late = seen.waits.shift();
		form.pay_another_way();
		assert.equal(form.status, 'ready');
		// The answer to a question asked before the click.
		form.reference_id = 'GPR-1';
		const answer = late();
		form.reference_id = null;
		await answer;
		assert.equal(form.status, shown, status);
	}
});

test('an invoice that is already settled has nothing to pay', async () => {
	const { form } = open_page({ invoice: owed(0) });
	await form.init();
	assert.equal(form.status, 'settled');
});

test('the checkout and the invoice are paid by the same block', () => {
	for (const path of [
		'pages/cart/checkout.html',
		'pages/account/invoice_payment.html',
	]) {
		const source = read(`themes/commera_standard/${path}`);
		assert.match(
			source,
			/{% include "components\/payment_methods\.html" %}/,
			path,
		);
		assert.match(
			source,
			/{% include "components\/payment_frame\.html" %}/,
			path,
		);
	}
});

test('a credit note the shop has not taken off yet closes the page', async () => {
	const credited = { ...owed(120), is_credited: true, payment_methods: [] };
	const { form } = open_page({ invoice: credited });
	await form.init();
	assert.equal(form.status, 'credited');
	form.pay_another_way();
	assert.equal(form.status, 'credited');
});

test('money the books do not show yet closes the page, however it is opened', async () => {
	const unbooked = { ...owed(120), is_unbooked: true, payment_methods: [] };
	const again = open_page({ invoice: unbooked });
	await again.form.init();
	assert.equal(again.form.status, 'unbooked');

	const { form } = open_page({
		reference_id: 'GPR-1',
		answers: [{ status: 'failed', invoice: unbooked }],
	});
	await form.init();
	assert.equal(form.status, 'unbooked');
	assert.equal(form.not_completed, false);
	form.pay_another_way();
	assert.equal(form.status, 'unbooked');
});
