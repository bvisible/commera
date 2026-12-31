// //// Neoffice — added file (no upstream equivalent). The card typed in the checkout, in Wallee's own fields.
// The stand-in answers as Wallee's iframe script does: IframeCheckoutHandler(method), create(), validate(), then submit(),
// which takes the whole window.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);
const UNREADABLE = 'The payment form could not be loaded.';
const PAGE = 'https://wallee.test/pay';
const LEAVING_WAIT = 30000;
const CARD = { id: 7, name: 'Carte' };
const TWINT = { id: 8, name: 'TWINT' };

function form_of(transaction, methods = [CARD]) {
	return {
		provider: 'wallee',
		mode: 'iframe',
		transaction,
		script_url: `https://wallee.test/${transaction}.js?token=${Math.random()}`,
		methods,
	};
}

function make_checkout({
	opened = [form_of('501')],
	paid_on = ['501', '501'],
	answers = [{ success: true }],
	draws = true,
	hidden = false,
	mute = false,
	start_payment,
	invoice,
} = {}) {
	const seen = { opened: [], calls: [], drawn: [], asked: [] };
	const box = {
		dataset: { cardFields: 'Wallee' },
		replaceChildren: () => seen.calls.push('emptied'),
	};
	const start = async (input) => {
		seen.calls.push('start_payment');
		seen.asked.push(input);
		if (start_payment) return start_payment(input);
		const transaction = paid_on[seen.asked.length - 1];
		return {
			action: 'embed',
			redirect_url: PAGE,
			embed: form_of(transaction),
		};
	};
	const open_fields = async (...asked) => {
		seen.opened.push(asked);
		const form = opened[seen.opened.length - 1];
		if (form instanceof Error) throw form;
		return form;
	};
	const page = {
		commera: {
			checkout: {
				start_payment: start,
				refresh: async () => {
					seen.calls.push('refresh');
					return { currency: 'CHF', summary: { total: 48 } };
				},
			},
			invoices: { start_payment: start, open_fields },
			payment_fields: { open: open_fields },
			cart: { get: async () => ({}) },
		},
		URL,
		getComputedStyle: () => ({ getPropertyValue: () => '' }),
		addEventListener() {},
		sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
		setTimeout(done, delay) {
			if (delay === LEAVING_WAIT) seen.stays = done;
			else if (!draws || mute) setImmediate(done);
		},
		location: { assign: (address) => seen.calls.push(`go ${address}`) },
	};
	page.document = {
		hidden,
		addEventListener() {},
		createElement: () => ({ remove() {} }),
		head: {
			append(element) {
				const transaction = element.src.match(/\/(\d+)\.js/)[1];
				page.IframeCheckoutHandler = (method) => {
					const on = {};
					return {
						setHeightChangeCallback: (told) => {
							on.height = told;
						},
						setValidationCallback: (told) => {
							on.answer = told;
						},
						create(given) {
							seen.drawn.push({ transaction, method, box: given });
							queueMicrotask(() => {
								on.height('0'); // Told first, before anything is drawn
								if (draws) on.height('521');
							});
						},
						validate() {
							seen.calls.push('validate');
							if (mute) return;
							const turn = seen.calls.filter((call) => call === 'validate');
							queueMicrotask(() =>
								on.answer(answers[turn.length - 1] ?? { success: true }),
							);
						},
						submit: () => {
							seen.calls.push(`submit ${transaction}`);
							seen.sent = method;
						},
					};
				};
				queueMicrotask(() => element.onload());
			},
		},
	};
	vm.createContext(page);
	for (const name of ['storefront.js', 'neo_storefront.js']) {
		vm.runInContext(readFileSync(new URL(name, SCRIPT), 'utf8'), page);
	}
	const provider_fields = { Wallee: { provider: 'wallee' } };
	const form = invoice
		? vm.runInContext('invoice_payment', page)({ invoice, provider_fields })
		: page.checkout({
				saved_addresses: [],
				saved_countries: {},
				country: 'Switzerland',
				phone_countries: [],
				default_address_format: {},
				provider_fields,
		  });
	form.$refs = {
		payment_frame: {
			dataset: { unreadable: UNREADABLE },
			style: {},
			replaceChildren() {},
		},
	};
	form.$root = { querySelectorAll: () => [{ dataset: {} }, box] };
	form.$nextTick = async () => {};
	form.$store = { cart: { cart: { total: 47 }, has_unavailable: false } };
	form.state = {
		currency: 'CHF',
		is_store_pickup: true,
		summary: { total: 47 },
	};
	return { form, seen, box };
}

async function choose_wallee(form) {
	form.payment_method = 'Wallee';
	await form.prepare_provider_button();
}

test('the fields are drawn in the line of Wallee as soon as it is chosen, before any payment', async () => {
	const { form, seen, box } = make_checkout();

	await choose_wallee(form);

	assert.equal(form.card_fields_ready, true);
	assert.equal(form.provider_button_loading, false);
	assert.deepEqual(seen.opened, [['Wallee']]);
	assert.deepEqual(seen.drawn, [{ transaction: '501', method: 7, box }]);
	assert.deepEqual(seen.asked, []);
});

test('the button opens the payment on the fields already typed, then sends them', async () => {
	const { form, seen } = make_checkout();
	await choose_wallee(form);
	seen.calls.length = 0;

	await form.pay();

	assert.deepEqual(seen.calls, ['validate', 'start_payment', 'submit 501']);
	assert.equal(seen.asked[0].payment_method, 'Wallee');
	assert.equal(seen.asked[0].expected_total, 47);
	assert.equal(seen.asked[0].draws_payment_form, true);
	assert.equal(form.busy, 'pay', 'the window is leaving: no second click');
});

test('a card left incomplete opens no payment, and the button works again', async () => {
	const { form, seen } = make_checkout({
		answers: [{ success: false }, { success: true }],
	});
	await choose_wallee(form);

	await form.pay();
	assert.deepEqual(seen.asked, []);
	assert.equal(form.busy, false);
	assert.equal(form.error, '', 'the fields say it themselves');
	await form.pay();

	assert.equal(seen.calls.at(-1), 'submit 501');
});

test('what was typed for another payment is never sent: the fields are drawn again on this one', async () => {
	const { form, seen } = make_checkout({ paid_on: ['502', '502'] });
	await choose_wallee(form);

	await form.pay();
	assert.ok(!seen.calls.some((call) => call.startsWith('submit')));
	assert.equal(form.error, UNREADABLE);
	assert.equal(form.busy, false);
	assert.equal(seen.drawn.at(-1).transaction, '502');
	await form.pay();

	assert.equal(seen.calls.at(-1), 'submit 502');
	assert.equal(seen.opened.length, 1, 'the payment said its own form');
});

for (const [what, given] of [
	['the server opens none', { opened: [null] }],
	['the server cannot be reached', { opened: [new Error('offline')] }],
	['the browser blocks the frame', { draws: false }],
]) {
	test(`without fields (${what}), Wallee's own page takes the payment`, async () => {
		const { form, seen } = make_checkout({
			...given,
			start_payment: () => ({ action: 'redirect', redirect_url: PAGE }),
		});
		await choose_wallee(form);

		assert.equal(form.card_fields_ready, false);
		assert.equal(form.provider_button_loading, false);
		await form.pay();

		assert.equal(seen.asked[0].draws_payment_form, false);
		assert.equal(seen.calls.at(-1), `go ${PAGE}`);
	});
}

test('fields that could not be drawn are tried again when Wallee is chosen again', async () => {
	const { form } = make_checkout({
		opened: [new Error('offline'), form_of('501')],
	});
	await choose_wallee(form);
	form.payment_method = 'Transfer Before Shipping';
	await form.prepare_provider_button();

	await choose_wallee(form);

	assert.equal(form.card_fields_ready, true);
});

test('what was typed is kept while the buyer looks at another method', async () => {
	const { form, seen } = make_checkout();
	await choose_wallee(form);
	form.payment_method = 'Transfer Before Shipping';
	await form.prepare_provider_button();
	assert.equal(form.card_fields_ready, false);

	await choose_wallee(form);

	assert.equal(form.card_fields_ready, true);
	assert.equal(seen.drawn.length, 1);
});

test('an account with several methods draws the one the buyer picks', async () => {
	const { form, seen } = make_checkout({
		opened: [form_of('501', [CARD, TWINT])],
	});
	await choose_wallee(form);
	assert.deepEqual(
		form.wallee_choices.map(({ name }) => name).join(),
		'Carte,TWINT',
	);

	await form.draw_wallee_choice(TWINT.id);
	await form.pay();

	assert.equal(form.wallee_choice, TWINT.id);
	assert.equal(seen.drawn.at(-1).method, TWINT.id);
	assert.equal(seen.calls.at(-1), 'submit 501');
});

test('the fields that were checked are the ones sent, whatever is picked meanwhile', async () => {
	const { form, seen } = make_checkout({
		opened: [form_of('501', [CARD, TWINT])],
		start_payment: async () => {
			await form.draw_wallee_choice(TWINT.id);
			return { action: 'embed', redirect_url: PAGE, embed: form_of('501') };
		},
	});
	await choose_wallee(form);

	await form.pay();

	assert.equal(seen.sent, CARD.id);
});

test('a window left in the background keeps its fields, drawn when the buyer comes back', async () => {
	const { form, seen } = make_checkout({ draws: false, hidden: true });

	await choose_wallee(form);

	assert.equal(form.card_fields_ready, true);
	assert.equal(seen.drawn.length, 1);
	assert.deepEqual(seen.calls, ['emptied']); // Before the drawing, never after it
});

test("fields that no longer answer give way to Wallee's own page", async () => {
	const { form, seen } = make_checkout({
		draws: false,
		hidden: true,
		mute: true,
		start_payment: async () => ({ action: 'redirect', redirect_url: PAGE }),
	});
	await choose_wallee(form);

	await form.pay();
	assert.equal(form.error, UNREADABLE);
	assert.equal(form.busy, false);
	assert.equal(seen.asked.length, 0);

	await form.pay();
	assert.equal(seen.asked.length, 1);
	assert.equal(seen.calls.at(-1), `go ${PAGE}`);
});

test('a window that Wallee does not take gives its button back', async () => {
	const { form, seen } = make_checkout();
	await choose_wallee(form);
	await form.pay();
	assert.equal(form.busy, 'pay');

	const first = seen.stays;
	first();

	assert.equal(form.busy, false);
	await form.pay();
	first();
	assert.equal(form.busy, 'pay', "the next payment's button is not its to free");
	assert.equal(seen.calls.filter((call) => call === 'submit 501').length, 2);
});

test('a total that changed is told, and the fields stay', async () => {
	const { form, seen } = make_checkout({
		start_payment: () => {
			const error = new Error('Your total has changed.');
			error.exc_type = 'CheckoutPriceChangedError';
			throw error;
		},
	});
	await choose_wallee(form);

	await form.pay();

	assert.ok(seen.calls.includes('refresh'));
	assert.equal(form.busy, false);
	assert.ok(!seen.calls.some((call) => call.startsWith('submit')));
});

test('an invoice of the account is paid in the same fields', async () => {
	const { form, seen } = make_checkout({
		invoice: { name: 'FA-1', currency: 'CHF', due: 47, payment_methods: [] },
	});
	await choose_wallee(form);

	assert.deepEqual(seen.opened, [['FA-1', 'Wallee']]);
	await form.pay();

	assert.equal(seen.asked[0].name, 'FA-1');
	assert.equal(seen.calls.at(-1), 'submit 501');
});
