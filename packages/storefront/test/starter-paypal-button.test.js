// //// Neoffice — added file (no upstream equivalent). PayPal's own button on the checkout (JavaScript SDK v6).
// The stand-in answers as PayPal's sandbox did (22.12.2026): start() settles once the window shows the order.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);
const SDK_ADDRESS = 'https://www.sandbox.paypal.com/web-sdk/v6/core';
const UNREADABLE = 'The payment form could not be loaded.';

function make_checkout({
	eligible = true,
	card = false,
	card_eligible = true,
	card_fails = false,
	card_form = true,
	while_drawn = () => {},
	script = 'loads',
	has_button = true,
	has_frame = true,
	window_fails = false,
	approves_at_once = false,
	method_fees,
	start_payment,
} = {}) {
	const seen = {
		scripts: [],
		instances: [],
		started: [],
		asked: [],
		calls: [],
	};
	const page = {
		commera: {
			checkout: {
				async start_payment(input) {
					seen.calls.push('start_payment');
					seen.asked.push(input);
					if (start_payment) return start_payment(input);
					const number = seen.asked.length;
					return {
						action: 'embed',
						redirect_url: 'https://paypal.test/page',
						embed: {
							provider: 'paypal',
							order_id: `ORDER-${number}`,
							confirmation_url: `/account/orders/confirmation?reference_id=GPR-${number}`,
						},
					};
				},
				async refresh() {
					seen.calls.push('refresh');
					return { summary: { total: 21 } };
				},
			},
			cart: { get: async () => seen.calls.push('cart') },
		},
		addEventListener() {},
		sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
		// Only the wait for the SDK asks for one: it runs out at once when the script never answers.
		setTimeout: (done) => script === 'silent' && setImmediate(done),
		location: { assign: (address) => seen.calls.push(`go ${address}`) },
	};
	page.document = {
		addEventListener() {},
		createElement: () => ({ remove() {} }),
		head: {
			append(element) {
				seen.scripts.push(element.src);
				page.paypal = {
					async createInstance(options) {
						seen.instances.push(options);
						return {
							findEligibleMethods: async (query) => {
								seen.query = query;
								return {
									isEligible: (key) =>
										key === 'card' ? card_eligible : eligible,
								};
							},
							createPayPalOneTimePaymentSession(callbacks) {
								seen.callbacks = callbacks;
								return {
									async start(options, order) {
										seen.calls.push('window');
										seen.started.push(options);
										if (window_fails) throw new Error('no window');
										seen.order = await order;
										if (approves_at_once) callbacks.onApprove(seen.order);
									},
								};
							},
							createPayPalGuestOneTimePaymentSession(callbacks) {
								if (!card_form) throw new Error('no card session');
								seen.card_callbacks = callbacks;
								return {
									async start(options, order) {
										// PayPal's own refusal, when the click reached start() through a submitted form.
										if (options.targetElement !== form.$refs.provider_card) {
											throw new Error('targetElement must be its button');
										}
										seen.calls.push('card form');
										seen.started.push(options);
										if (card_fails) throw new Error('no form');
										seen.order = await order;
										while_drawn(form);
									},
									cancel: () => seen.calls.push('card cancelled'),
								};
							},
						};
					},
				};
				if (script === 'silent') return;
				queueMicrotask(() =>
					script === 'blocked' ? element.onerror() : element.onload(),
				);
			},
		},
	};
	vm.createContext(page);
	vm.runInContext(readFileSync(SCRIPT, 'utf8'), page);
	vm.runInContext(
		readFileSync(new URL('neo_storefront.js', SCRIPT), 'utf8'),
		page,
	);
	const form = page.checkout({
		saved_addresses: [],
		saved_countries: {},
		country: 'Switzerland',
		phone_countries: [],
		default_address_format: {},
		provider_buttons: has_button
			? {
					PayPal: {
						provider: 'paypal',
						client_id: 'public-id',
						script_url: SDK_ADDRESS,
						locale: 'fr-CH',
						card,
					},
				}
			: {},
	});
	form.$refs = has_frame
		? {
				payment_frame: {
					dataset: { unreadable: UNREADABLE },
					style: {},
					replaceChildren() {},
				},
				provider_card: {
					removeAttribute: (name) => seen.calls.push(`card button ${name} off`),
				},
			}
		: {};
	form.$store = { cart: { cart: { total: 20 }, has_unavailable: false } };
	form.state = {
		currency: 'CHF',
		is_store_pickup: true,
		summary: { total: 20, method_fees },
	};
	return { form, seen, page };
}

async function choose_paypal(form) {
	form.payment_method = 'PayPal';
	await form.prepare_provider_button();
}

test("PayPal's button replaces ours once its SDK is ready", async () => {
	const { form, seen } = make_checkout();
	form.payment_method = 'PayPal';

	assert.equal(form.shows_provider_button, false);
	await form.prepare_provider_button();

	assert.equal(form.shows_provider_button, true);
	assert.deepEqual(seen.scripts, [SDK_ADDRESS]);
	assert.equal(seen.instances[0].clientId, 'public-id');
	assert.equal(seen.instances[0].locale, 'fr-CH');
	assert.equal(seen.query.currencyCode, 'CHF');
});

test('another method keeps our own button and loads nothing from PayPal', async () => {
	const { form, seen } = make_checkout();
	form.payment_method = 'Stripe';

	await form.prepare_provider_button();

	assert.equal(form.shows_provider_button, false);
	assert.deepEqual(seen.scripts, []);
});

test('coming back to PayPal does not load its SDK again', async () => {
	const { form, seen } = make_checkout();
	await choose_paypal(form);
	form.payment_method = 'Stripe';
	await form.prepare_provider_button();
	assert.equal(form.shows_provider_button, false);

	await choose_paypal(form);

	assert.equal(form.shows_provider_button, true);
	assert.equal(seen.instances.length, 1);
});

test('the window opens on the click, and gets the order our server opened', async () => {
	const { form, seen } = make_checkout();
	await choose_paypal(form);

	const paying = form.pay();
	// Before anything is awaited: a browser refuses a window that opens later than the click.
	assert.deepEqual(seen.calls, ['window']);
	await paying;

	assert.equal(seen.started[0].presentationMode, 'auto');
	assert.equal(seen.order.orderId, 'ORDER-1');
	assert.equal(seen.asked[0].payment_method, 'PayPal');
	assert.equal(seen.asked[0].expected_total, 20);
	assert.equal(seen.asked[0].draws_payment_form, true);
	assert.ok(!seen.calls.some((call) => call.startsWith('go')));
});

test('a double click opens one window and one order', async () => {
	const { form, seen } = make_checkout();
	await choose_paypal(form);

	await Promise.all([form.pay(), form.pay()]);

	assert.equal(seen.started.length, 1);
	assert.equal(seen.asked.length, 1);
});

test('an approved payment goes to the confirmation page, still busy', async () => {
	const { form, seen } = make_checkout();
	await choose_paypal(form);
	await form.pay();

	seen.callbacks.onApprove({ orderId: 'ORDER-1' });

	assert.equal(
		seen.calls.at(-1),
		'go /account/orders/confirmation?reference_id=GPR-1',
	);
	assert.equal(form.busy, 'pay');
});

test('an approval told before the window is reported open keeps the page busy', async () => {
	const { form, seen } = make_checkout({ approves_at_once: true });
	await choose_paypal(form);

	await form.pay();

	assert.equal(form.busy, 'pay');
	assert.equal(
		seen.calls.at(-1),
		'go /account/orders/confirmation?reference_id=GPR-1',
	);
});

test('the approval of an order leads to the page of that order', async () => {
	const { form, seen } = make_checkout();
	await choose_paypal(form);
	await form.pay();
	await form.pay();

	seen.callbacks.onApprove({ orderId: 'ORDER-1' });

	assert.equal(
		seen.calls.at(-1),
		'go /account/orders/confirmation?reference_id=GPR-1',
	);
	seen.callbacks.onApprove({});
	assert.equal(
		seen.calls.at(-1),
		'go /account/orders/confirmation?reference_id=GPR-2',
	);
});

test('a late failure of PayPal is not told under another method', async () => {
	const { form, seen } = make_checkout();
	await choose_paypal(form);
	await form.pay();
	form.payment_method = 'Stripe';
	await form.prepare_provider_button();
	form.busy = 'pay'; // Stripe's own start

	seen.callbacks.onCancel();
	seen.callbacks.onError(new Error('PayPal internals'));

	assert.equal(form.error, '');
	assert.equal(form.busy, 'pay');
	form.busy = false;
	form.payment_method = 'PayPal';
	form.prepare_provider_button();
	assert.equal(form.shows_provider_button, false);
});

test('a closed window leaves the buyer free to pay again, told or not by PayPal', async () => {
	for (const told of [true, false]) {
		const { form, seen } = make_checkout();
		await choose_paypal(form);
		await form.pay();

		if (told) seen.callbacks.onCancel({ orderId: 'ORDER-1' });

		assert.equal(form.busy, false);
		assert.equal(form.error, '');
		await form.pay();
		assert.equal(seen.started.length, 2);
	}
});

test('a refusal of our server is said in its own words, and a changed price is read again', async () => {
	const { form, seen } = make_checkout({
		start_payment() {
			throw Object.assign(new Error('The price has changed.'), {
				exc_type: 'CheckoutPriceChangedError',
			});
		},
	});
	await choose_paypal(form);

	await form.pay();

	assert.equal(form.error, 'The price has changed.');
	assert.equal(form.busy, false);
	// The cart too: a code the server took off kept its tag beside the refusal.
	assert.deepEqual(seen.calls.slice(-2), ['refresh', 'cart']);
});

test("a failure of PayPal says so, and the next click goes by PayPal's own page", async () => {
	const { form, seen } = make_checkout();
	await choose_paypal(form);
	await form.pay();

	seen.callbacks.onError(new Error('PayPal internals'));

	assert.equal(form.error, UNREADABLE);
	assert.equal(form.busy, false);
	assert.equal(form.shows_provider_button, false);
	await form.pay();
	assert.equal(form.error, '');
	assert.equal(seen.calls.at(-1), 'go https://paypal.test/page');
});

test("a window that does not open hands the same order to PayPal's own page", async () => {
	const { form, seen } = make_checkout({ window_fails: true });
	await choose_paypal(form);

	await form.pay();

	assert.equal(seen.calls.at(-1), 'go https://paypal.test/page');
	assert.equal(seen.asked.length, 1);
	assert.equal(form.error, '');
	assert.equal(form.busy, 'pay');
});

test('our own button waits while the SDK loads', async () => {
	const { form } = make_checkout();
	form.payment_method = 'PayPal';

	const loading = form.prepare_provider_button();
	assert.equal(form.provider_button_loading, true);
	await loading;

	assert.equal(form.provider_button_loading, false);
});

test('a method picked while the SDK loads keeps its own button', async () => {
	const { form } = make_checkout();
	form.payment_method = 'PayPal';
	const loading = form.prepare_provider_button();
	form.payment_method = 'Stripe';
	await form.prepare_provider_button();
	await loading;

	assert.equal(form.shows_provider_button, false);
	assert.equal(form.provider_button_loading, false);
	assert.equal(form.error, '');
});

for (const [trouble, options] of [
	['a script the browser blocks', { script: 'blocked' }],
	['a script that never answers', { script: 'silent' }],
	['a shop PayPal turns down', { eligible: false }],
]) {
	test(`${trouble} leaves our own button, which pays on PayPal's page`, async () => {
		const { form, seen } = make_checkout(options);
		await choose_paypal(form);
		assert.equal(form.shows_provider_button, false);
		assert.equal(form.provider_button_loading, false);
		assert.equal(form.error, '');

		await form.pay();

		assert.equal(seen.asked.length, 1);
		assert.equal(seen.calls.at(-1), 'go https://paypal.test/page');
	});
}

test('a template that has no room for a form keeps the page of PayPal', async () => {
	const { form, seen } = make_checkout({
		has_frame: false,
		start_payment: () => ({
			action: 'redirect',
			redirect_url: 'https://paypal.test/page',
			embed: null,
		}),
	});
	await choose_paypal(form);

	await form.pay();

	assert.deepEqual(seen.scripts, []);
	assert.equal(seen.asked[0].draws_payment_form, false);
	assert.equal(seen.calls.at(-1), 'go https://paypal.test/page');
});

test('the total shown and sent holds the surcharge of the chosen method alone', async () => {
	const { form, seen, page } = make_checkout({
		method_fees: {
			PayPal: { amount: 0.5, total: 20.5, included_tax: { total: 1.54 } },
		},
	});
	const summary_of_the_page = Object.assign(page.order_summary(), {
		summary: { tax_summary: { added: null, included: { total: 1.5 } } },
	});
	assert.equal(form.total, 20);
	assert.equal(summary_of_the_page.tax_summary.included.total, 1.5);
	await choose_paypal(form);
	summary_of_the_page.method_fee = form.method_fee;
	assert.equal(summary_of_the_page.tax_summary.included.total, 1.54);
	assert.equal(form.total, 20.5);
	assert.equal(form.method_fee.amount, 0.5);

	await form.pay();

	assert.equal(seen.asked[0].expected_total, 20.5);
});

test("a page without the button sends the buyer to PayPal's own page", async () => {
	const { form, seen } = make_checkout({ has_button: false });
	await choose_paypal(form);

	await form.pay();

	assert.equal(seen.calls.at(-1), 'go https://paypal.test/page');
	assert.deepEqual(seen.scripts, []);
});

async function open_card_form(form) {
	await choose_paypal(form);
	form.provider_choice = 'card';
	await form.pay();
}

test('a card without a PayPal account is offered where the shop has no other card line and PayPal takes it', async () => {
	for (const [options, shown] of [
		[{ card: true }, true],
		[{ card: false }, false],
		[{ card: true, card_eligible: false }, false],
	]) {
		const { form, seen } = make_checkout(options);
		await choose_paypal(form);

		assert.equal(form.shows_provider_button, true);
		assert.equal(form.shows_provider_card, shown);
		assert.equal(
			seen.instances[0].components.includes('paypal-guest-payments'),
			options.card,
		);
	}
});

test('the buyer reads that a card is taken before choosing PayPal, and its SDK is loaded once', async () => {
	const { form, seen } = make_checkout({ card: true });
	assert.equal(form.provider_cards.length, 0);

	form.show_payment_methods([{ id: 'PayPal' }, { id: 'TWINT' }]);
	form.show_payment_methods([{ id: 'PayPal' }, { id: 'TWINT' }]);
	await choose_paypal(form);

	assert.equal(form.provider_cards.join(), 'PayPal');
	assert.equal(form.shows_provider_card, true);
	assert.equal(seen.instances.length, 1);
});

test('nothing of PayPal is loaded before it is chosen when the shop sells cards elsewhere', async () => {
	const { form, seen } = make_checkout();

	form.show_payment_methods([{ id: 'PayPal' }, { id: 'Stripe' }]);

	assert.deepEqual(seen.scripts, []);
});

test('the card form takes the place of the other methods, for the order our server opened', async () => {
	const { form, seen } = make_checkout({ card: true });
	await open_card_form(form);

	assert.deepEqual(seen.calls, ['card form', 'start_payment']);
	assert.equal(seen.order.orderId, 'ORDER-1');
	assert.equal(seen.asked[0].draws_payment_form, true);
	assert.equal(form.payment_form.mode, 'card');
	assert.equal(form.shows_provider_button, false);
	assert.equal(form.busy, false);

	seen.card_callbacks.onApprove({ orderId: 'ORDER-1' });

	assert.equal(
		seen.calls.at(-1),
		'go /account/orders/confirmation?reference_id=GPR-1',
	);
	assert.equal(form.busy, 'pay');
});

test('a double click on the card button opens one form and one order', async () => {
	const { form, seen } = make_checkout({ card: true });
	await choose_paypal(form);
	form.provider_choice = 'card';

	await Promise.all([form.pay(), form.pay()]);

	assert.equal(seen.started.length, 1);
	assert.equal(seen.asked.length, 1);
});

test('a card form closed by us or by its own cross gives the methods back', async () => {
	const { form, seen } = make_checkout({ card: true });
	await open_card_form(form);

	form.close_payment_form();

	assert.deepEqual(seen.calls.slice(-2), [
		'card cancelled',
		'card button disabled off',
	]);
	assert.equal(form.payment_form, null);
	assert.equal(form.shows_provider_card, true);

	await form.pay();
	assert.equal(form.payment_form.mode, 'card');
	const cancelled = () =>
		seen.calls.filter((call) => call === 'card cancelled').length;
	assert.equal(cancelled(), 1);
	seen.card_callbacks.onCancel({ orderId: 'ORDER-2' });
	assert.equal(form.payment_form, null);
	assert.equal(form.shows_provider_card, true);
	assert.equal(cancelled(), 1);
});

test('a card form that does not open says so, and the next click asks for the page with a card form', async () => {
	const { form, seen } = make_checkout({ card: true, card_fails: true });
	await open_card_form(form);

	assert.equal(form.error, UNREADABLE);
	assert.equal(form.busy, false);
	assert.equal(form.payment_form, null);
	assert.ok(!seen.calls.some((call) => call.startsWith('go')));
	assert.equal(form.shows_provider_button, false);

	await form.pay();
	assert.equal(seen.asked[1].draws_payment_form, false);
	assert.equal(seen.calls.at(-1), 'go https://paypal.test/page');
});

test("without PayPal's button the server is asked for PayPal's own page", async () => {
	const { form, seen } = make_checkout({ card: true, script: 'blocked' });
	await choose_paypal(form);

	await form.pay();

	assert.equal(seen.asked[0].draws_payment_form, false);
	assert.equal(form.provider_cards.length, 0);
});

test("the PayPal button keeps opening PayPal's window beside the card button", async () => {
	const { form, seen } = make_checkout({ card: true });
	await open_card_form(form);
	form.close_payment_form();
	form.provider_choice = 'account';

	await form.pay();

	assert.equal(seen.calls.at(-2), 'window');
	assert.equal(form.payment_form, null);
});

test("Enter in a field left on the page opens no second order beside a gateway's form", async () => {
	const { form, seen } = make_checkout({ card: true });
	await open_card_form(form);

	await form.pay();
	form.payment_form = { provider: 'stripe' };
	await form.pay();

	assert.equal(seen.asked.length, 1);
});

test('a cart that changed while the card form was being drawn closes it', async () => {
	const { form, seen } = make_checkout({
		card: true,
		while_drawn: (page) => {
			page.state = { ...page.state, summary: { total: 10 } };
		},
	});
	await open_card_form(form);

	assert.equal(form.payment_form, null);
	assert.ok(seen.calls.includes('card cancelled'));
	assert.equal(form.shows_provider_card, true);
});

test('an order asked after PayPal failed, or under another method, is still the one PayPal can show', async () => {
	const { form, seen } = make_checkout();
	await choose_paypal(form);
	let go_on;
	form.queue(
		() =>
			new Promise((resolve) => {
				go_on = resolve;
			}),
	);
	const paying = form.pay();
	await new Promise(setImmediate);
	seen.callbacks.onError(new Error('PayPal internals'));
	form.payment_method = 'Stripe';
	go_on();
	await paying;

	assert.equal(seen.asked[0].payment_method, 'PayPal');
	assert.equal(seen.asked[0].draws_payment_form, true);
});

test('a card form PayPal cannot make leaves the button of its accounts', async () => {
	const { form } = make_checkout({ card: true, card_form: false });
	await choose_paypal(form);

	assert.equal(form.shows_provider_button, true);
	assert.equal(form.shows_provider_card, false);
});

test("the window of PayPal's accounts, closed late, leaves the card form alone", async () => {
	const { form, seen } = make_checkout({ card: true });
	await open_card_form(form);

	seen.callbacks.onCancel({ orderId: 'ORDER-0' });
	assert.equal(form.payment_form.mode, 'card');

	seen.card_callbacks.onError(new Error('PayPal internals'));
	assert.equal(form.payment_form, null);
	assert.equal(form.error, UNREADABLE);
	assert.ok(seen.calls.includes('card cancelled'));
});
