// //// Neoffice — added file (no upstream equivalent). The card typed in the checkout, in Stripe's own fields.
// The stand-in answers as Stripe.js does: elements() in « deferred » mode, submit(), then confirmPayment().
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);
const UNREADABLE = 'The payment form could not be loaded.';
const PAID = '/account/orders/confirmation?reference_id=GPR-1';
const TWINT = { currency: 'CHF', least: 50, most: 500000 };

function make_checkout({
	script = 'loads',
	draws = true,
	twint = null,
	total = 47,
	currency = 'CHF',
	incomplete = false,
	answers = [{ paymentIntent: { status: 'succeeded' } }],
	embed = {},
	start_payment,
	read_cart = async () => ({}),
} = {}) {
	const seen = { scripts: [], drawn: [], asked: [], calls: [], confirmed: [] };
	const boxes = { card: { dataset: { cardFields: 'Stripe' } } };
	const page = {
		commera: {
			checkout: {
				async start_payment(input) {
					seen.calls.push('start_payment');
					seen.asked.push(input);
					if (start_payment) return start_payment(input);
					return {
						action: 'embed',
						redirect_url: 'https://shop.test/cart/checkout',
						embed: {
							provider: 'stripe',
							client_secret: `pi_${seen.asked.length}_secret`,
							amount: Math.round(input.expected_total * 100),
							ways: seen.drawn.at(-1).options.paymentMethodTypes,
							billing_details: { name: 'Claire Morel' },
							confirmation_url: PAID,
							...embed,
						},
					};
				},
				async refresh() {
					seen.calls.push('refresh');
					return { currency, summary: { total: total + 1 } };
				},
			},
			cart: { get: () => read_cart() },
		},
		URL,
		getComputedStyle: () => ({
			getPropertyValue: (name) => (name === '--ink-gray-9' ? ' #112233 ' : ''),
			fontFamily: 'Inter',
		}),
		addEventListener() {},
		sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
		setTimeout: (done) => script === 'silent' && setImmediate(done),
		location: {
			href: 'https://shop.test/cart/checkout',
			toString: () => 'https://shop.test/cart/checkout',
			assign: (address) => seen.calls.push(`go ${address}`),
		},
	};
	page.document = {
		addEventListener() {},
		createElement: () => ({ remove() {} }),
		head: {
			append(element) {
				seen.scripts.push(element.src);
				page.Stripe = (key) => ({
					elements(options) {
						const fields = { key, options, updates: [], destroyed: false };
						seen.drawn.push(fields);
						return {
							create: (kind, given) => {
								fields.kind = kind;
								fields.given = given;
								const on = {};
								return {
									on: (event, told) => {
										on[event] = told;
									},
									mount: (box) => {
										fields.box = box;
										queueMicrotask(draws ? on.ready : on.loaderror);
									},
									destroy: () => {
										fields.destroyed = true;
									},
								};
							},
							update: (changes) => fields.updates.push(changes),
							async submit() {
								seen.calls.push('submit');
								return incomplete
									? {
											error: {
												type: 'validation_error',
												message: 'incomplete',
											},
									  }
									: {};
							},
						};
					},
					async confirmPayment(asked) {
						seen.calls.push('confirm');
						seen.confirmed.push(asked);
						return answers[seen.confirmed.length - 1];
					},
				});
				if (script === 'silent') return;
				queueMicrotask(() =>
					script === 'blocked' ? element.onerror() : element.onload(),
				);
			},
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
		provider_fields: {
			Stripe: {
				provider: 'stripe',
				publishable_key: 'pk_test_shop',
				locale: 'fr',
				twint,
			},
		},
	});
	form.$refs = {
		payment_frame: {
			dataset: { unreadable: UNREADABLE },
			style: {},
			replaceChildren() {},
		},
	};
	form.$root = { querySelectorAll: () => [boxes.card] };
	form.$nextTick = async () => {};
	form.$store = { cart: { cart: { total }, has_unavailable: false } };
	form.state = { currency, is_store_pickup: true, summary: { total } };
	return { form, seen, boxes };
}

async function choose_card(form) {
	form.payment_method = 'Stripe';
	await form.prepare_provider_button();
}

test('the fields of the card are drawn as soon as the card is chosen, and nothing is asked of the server', async () => {
	const { form, seen, boxes } = make_checkout();

	await choose_card(form);

	assert.equal(form.card_fields_ready, true);
	assert.equal(form.provider_button_loading, false);
	const [fields] = seen.drawn;
	assert.equal(fields.key, 'pk_test_shop');
	assert.equal(fields.kind, 'payment');
	assert.equal(fields.box, boxes.card);
	assert.deepEqual(
		{ ...fields.options, appearance: null, paymentMethodTypes: null },
		{
			mode: 'payment',
			amount: 4700,
			currency: 'chf',
			locale: 'fr',
			appearance: null,
			paymentMethodTypes: null,
		},
	);
	assert.equal([...fields.options.paymentMethodTypes].join(), 'card');
	assert.equal(fields.options.appearance.variables.colorText, '#112233');
	assert.deepEqual(seen.asked, []);
});

const CARD = { id: 'Stripe', title: 'Credit Card' };
const TRANSFER = { id: 'Transfer Before Shipping', title: 'Bank transfer' };

test('a shop that puts the card first shows its fields without a click', () => {
	const { form } = make_checkout();

	form.show_payment_methods([CARD, TRANSFER]);

	assert.equal(form.payment_method, 'Stripe');
});

test('the choice stays with the buyer when another method comes first, when the card costs more or before the delivery', () => {
	const transfer_first = make_checkout().form;
	transfer_first.show_payment_methods([TRANSFER, CARD]);
	assert.equal(transfer_first.payment_method, '');

	const with_a_fee = make_checkout().form;
	with_a_fee.state.summary.method_fees = { Stripe: { amount: 1.2 } };
	with_a_fee.show_payment_methods([CARD, TRANSFER]);
	assert.equal(with_a_fee.payment_method, '');

	const no_delivery = make_checkout().form;
	no_delivery.state.is_store_pickup = false;
	no_delivery.shipping_options = [{ id: 'post' }, { id: 'courier' }];
	no_delivery.show_payment_methods([CARD, TRANSFER]);
	assert.equal(no_delivery.payment_method, '');
});

test('what the buyer chose is not taken from them when the list is read again', () => {
	const { form } = make_checkout();
	form.payment_method = TRANSFER.id;

	form.show_payment_methods([CARD, TRANSFER]);

	assert.equal(form.payment_method, TRANSFER.id);
});

test('the button pays what was typed, then the buyer goes to the confirmation', async () => {
	const { form, seen } = make_checkout();
	await choose_card(form);

	await form.pay();

	assert.deepEqual(seen.calls, [
		'submit',
		'start_payment',
		'confirm',
		`go ${PAID}`,
	]);
	assert.equal(seen.asked[0].payment_method, 'Stripe');
	assert.equal(seen.asked[0].expected_total, 47);
	assert.equal(seen.asked[0].draws_payment_form, true);
	const [confirmed] = seen.confirmed;
	assert.equal(confirmed.clientSecret, 'pi_1_secret');
	assert.equal(confirmed.redirect, 'if_required');
	assert.equal(confirmed.confirmParams.return_url, `https://shop.test${PAID}`);
	assert.equal(
		confirmed.confirmParams.payment_method_data.billing_details.name,
		'Claire Morel',
	);
	assert.equal(form.busy, 'pay', 'the page is leaving: no second click');
});

test('a card left incomplete opens no payment, and the button works again', async () => {
	const { form, seen } = make_checkout({ incomplete: true });
	await choose_card(form);

	await form.pay();

	assert.deepEqual(seen.calls, ['submit']);
	assert.equal(form.busy, false);
	assert.equal(form.error, '', 'the fields say it themselves');
});

test('a refused card is said, and another one can be typed at once', async () => {
	const { form, seen } = make_checkout({
		answers: [
			{
				error: {
					message: 'Your card was declined.',
					payment_intent: { status: 'requires_payment_method' },
				},
			},
			{ paymentIntent: { status: 'succeeded' } },
		],
	});
	await choose_card(form);

	await form.pay();
	assert.equal(form.error, 'Your card was declined.');
	assert.equal(form.busy, false);
	assert.equal(form.card_fields_ready, true);
	await form.pay();

	assert.equal(seen.confirmed[1].clientSecret, 'pi_2_secret');
	assert.equal(seen.calls.at(-1), `go ${PAID}`);
});

test('a payment that went through before the error still leads to the order', async () => {
	const { form, seen } = make_checkout({
		answers: [
			{
				error: {
					message: 'Already confirmed.',
					payment_intent: { status: 'succeeded' },
				},
			},
		],
	});
	await choose_card(form);

	await form.pay();

	assert.equal(seen.calls.at(-1), `go ${PAID}`);
});

for (const script of ['blocked', 'silent']) {
	test(`without Stripe's fields (script ${script}), Stripe's own page takes the card`, async () => {
		const { form, seen } = make_checkout({
			script,
			start_payment: () => ({
				action: 'redirect',
				redirect_url: 'https://checkout.stripe.test/1',
			}),
		});
		await choose_card(form);

		assert.equal(form.card_fields_ready, false);
		assert.equal(form.provider_button_loading, false);
		await form.pay();

		assert.equal(seen.asked[0].draws_payment_form, false);
		assert.equal(seen.calls.at(-1), 'go https://checkout.stripe.test/1');
	});
}

test('fields Stripe cannot draw leave its own page too', async () => {
	const { form, seen } = make_checkout({ draws: false });

	await choose_card(form);

	assert.equal(form.card_fields_ready, false);
	assert.equal(seen.drawn[0].destroyed, true);
});

test('another method keeps our button, and the card typed before is still there', async () => {
	const { form, seen } = make_checkout();
	await choose_card(form);
	form.payment_method = 'Transfer Before Shipping';
	await form.prepare_provider_button();
	assert.equal(form.card_fields_ready, false);

	await choose_card(form);

	assert.equal(form.card_fields_ready, true);
	assert.equal(seen.drawn.length, 1);
});

test('the line drawn again (another address) has its fields drawn again', async () => {
	const { form, seen, boxes } = make_checkout();
	await choose_card(form);
	boxes.card = { dataset: { cardFields: 'Stripe' } };

	await form.prepare_provider_button();

	assert.equal(seen.drawn.length, 2);
	assert.equal(seen.drawn[0].destroyed, true);
	assert.equal(seen.drawn[1].box, boxes.card);
});

test('the card is charged the total of the moment', async () => {
	const { form, seen } = make_checkout();
	await choose_card(form);
	form.state = { ...form.state, summary: { total: 60 } };

	await form.pay();

	assert.equal(seen.drawn[0].updates[0].amount, 6000);
	assert.equal(seen.asked[0].expected_total, 60);
});

test('TWINT stands beside the card where Stripe takes it for this amount', async () => {
	const shown = async (given) => {
		const { form, seen } = make_checkout({ twint: TWINT, ...given });
		await choose_card(form);
		return [...seen.drawn[0].options.paymentMethodTypes].join();
	};

	assert.equal(await shown({}), 'card,twint');
	assert.equal(await shown({ total: 5000.01 }), 'card');
	assert.equal(await shown({ currency: 'EUR' }), 'card');
});

test('when Stripe no longer takes TWINT, the fields are drawn again for the card', async () => {
	const { form, seen } = make_checkout({
		twint: TWINT,
		embed: { ways: ['card'] },
	});
	await choose_card(form);

	await form.pay();
	assert.equal(form.error, UNREADABLE);
	assert.deepEqual(seen.confirmed, []);
	assert.equal([...seen.drawn[1].options.paymentMethodTypes].join(), 'card');
	await form.pay();

	assert.equal(seen.calls.at(-1), `go ${PAID}`);
});

test('when Stripe takes TWINT after all, the fields are drawn again with it, and the next click pays', async () => {
	const { form, seen } = make_checkout({
		embed: { ways: ['card', 'twint'], twint: TWINT },
	});
	await choose_card(form);

	await form.pay();
	assert.equal(form.error, UNREADABLE);
	assert.equal(form.card_fields_ready, true);
	assert.equal(
		[...seen.drawn[1].options.paymentMethodTypes].join(),
		'card,twint',
	);
	await form.pay();

	assert.equal(seen.calls.at(-1), `go ${PAID}`);
});

test('a total that brings TWINT back draws the fields again before the click', async () => {
	const { form, seen } = make_checkout({ twint: TWINT, total: 5200 });
	await choose_card(form);
	assert.equal([...seen.drawn[0].options.paymentMethodTypes].join(), 'card');

	form.state = { ...form.state, summary: { total: 4900 } };
	await form.follow_the_total();

	assert.equal(
		[...seen.drawn[1].options.paymentMethodTypes].join(),
		'card,twint',
	);
	form.state = { ...form.state, summary: { total: 4800 } };
	await form.follow_the_total();
	assert.equal(seen.drawn.length, 2, 'what was typed stays');
});

test('Stripe refuses the TWINT the settings name: the card pays at the second click', async () => {
	const { form, seen } = make_checkout({
		twint: TWINT,
		total: 47,
		embed: { ways: ['card'], twint: TWINT },
	});
	await choose_card(form);
	await form.pay();
	assert.equal(seen.confirmed.length, 0);

	await form.follow_the_total(); // the page is no longer busy
	await form.pay();

	assert.equal(seen.confirmed.length, 1);
	assert.equal(seen.calls.at(-1), `go ${PAID}`);
});

test('another method chosen while the click waits: the payment asked for stays the one of the card', async () => {
	const { form, seen } = make_checkout({
		twint: TWINT,
		start_payment: async () => {
			form.payment_method = 'Transfer Before Shipping';
			return {
				action: 'embed',
				redirect_url: 'https://shop.test/cart/checkout',
				embed: { provider: 'stripe', ways: ['card'], twint: null },
			};
		},
	});
	await choose_card(form);

	await form.pay();

	assert.equal(seen.asked[0].draws_payment_form, true);
	assert.equal(form.error, UNREADABLE);
	assert.equal(form.busy, false);
	assert.equal(seen.drawn.length, 1, 'the fields of a method left alone');
});

test('what the server said of TWINT stays true for the next totals', async () => {
	const { form, seen } = make_checkout({
		twint: TWINT,
		embed: { ways: ['card'], twint: null },
	});
	await choose_card(form);
	await form.pay();

	form.state = { ...form.state, summary: { total: 60 } };
	await form.follow_the_total();

	assert.equal(seen.drawn.length, 2, 'TWINT does not come back by itself');
});

test('another delivery moves the total while the page is busy: the fields follow once it is over', async () => {
	const { form, seen } = make_checkout({ twint: TWINT, total: 5200 });
	const watched = {};
	form.$watch = (name, told) => {
		watched[name] = told;
	};
	form.refresh = async () => {};
	await form.init();
	await choose_card(form);

	form.busy = 'delivery';
	form.state = { ...form.state, summary: { total: 4900 } };
	await watched.total();
	assert.equal(seen.drawn.length, 1);
	form.busy = false;
	await watched.busy();

	assert.equal(
		[...seen.drawn[1].options.paymentMethodTypes].join(),
		'card,twint',
	);
});

test('the total moves right after another method is chosen: the fields left behind ask for nothing', async () => {
	const { form, seen } = make_checkout({ twint: TWINT });
	await choose_card(form);

	form.payment_method = TRANSFER.id;
	form.state = { ...form.state, summary: { total: 0 } };
	await form.follow_the_total();

	assert.equal(seen.drawn.length, 1);
});

test('the button says « Pay » only for a method that is paid now', () => {
	const { form } = make_checkout();
	form.show_payment_methods([CARD, { ...TRANSFER, is_paid_later: true }]);
	assert.equal(form.is_paid_later, false);

	form.payment_method = TRANSFER.id;

	assert.equal(form.is_paid_later, true);
});

// What the page watches, as Alpine tells it: every watcher of a name, with the value and the one before.
async function watch(form) {
	const watched = {};
	form.$watch = (name, told) => (watched[name] ??= []).push(told);
	form.refresh = async () => {};
	await form.init();
	return async (name, now, before) => {
		for (const told of watched[name]) await told(now, before);
	};
}

test('a cart changed in another tab: its lines follow the total beside them', async () => {
	const line = (item_code, qty = 1) => ({ item_code, qty });
	let reads = 0;
	const { form } = make_checkout({
		read_cart: async () => ({ lines: [line('SHIRT-L')], reads: ++reads }),
	});
	const tell = await watch(form);
	form.$store.cart.cart = { lines: [line('SHIRT-M')] };
	const receive = async (...items) => {
		form.state = { ...form.state, items };
		await tell('state');
	};

	// An article given by a rule is in the checkout, never in the cart: read once, then known.
	await receive(line('SHIRT-M'), line('GIFT'));
	await receive(line('SHIRT-M'), line('GIFT'));
	assert.equal(reads, 1, 'the same articles are not read again');
	form.$store.cart.cart = { lines: [line('SHIRT-M')] };

	await receive(line('SHIRT-L'), line('GIFT')); // as many, of another size
	assert.equal(form.$store.cart.cart.lines[0].item_code, 'SHIRT-L');
	assert.equal(reads, 2);
});

test('a cart changed in another tab before the first address is saved: its lines follow', async () => {
	const line = (item_code, qty = 1, more = {}) => ({ item_code, qty, ...more });
	const elsewhere = { lines: [line('SHIRT', 2), line('CAP')] };
	let reads = 0;
	const { form } = make_checkout({
		read_cart: async () => {
			reads += 1;
			return elsewhere;
		},
	});
	const tell = await watch(form);
	const receive = async (shown, ...items) => {
		form.articles = null; // the first checkout of this buyer
		form.$store.cart.cart = shown;
		form.state = { ...form.state, items };
		await tell('state');
	};

	const kept = {
		lines: [
			line('CAP'),
			line('SHIRT', 2),
			line('SOCKS', 1, { selected: false }),
		],
	};
	await receive(kept, line('SHIRT', 2), line('CAP'));
	assert.equal(
		reads,
		0,
		'the same articles, whatever their order; the one unticked waits',
	);

	await receive({ lines: [line('SHIRT', 2)] }, line('SHIRT', 2), line('CAP'));
	assert.equal(form.$store.cart.cart, elsewhere);
	assert.equal(reads, 1);
});

test('a slow read of the cart never covers a newer one', async () => {
	let answer;
	const { form } = make_checkout({
		read_cart: () =>
			new Promise((resolve) => {
				answer = resolve;
			}),
	});
	const reading = form.read_the_cart();
	const newer = { lines: [], coupon_code: 'NOEL' };
	form.$store.cart.cart = newer;
	answer({ lines: [] });
	await reading;

	assert.equal(form.$store.cart.cart, newer);
});

test('of two reads of the cart, the last one asked is kept', async () => {
	const answers = [];
	const { form } = make_checkout({
		read_cart: () => new Promise((resolve) => answers.push(resolve)),
	});
	const reading = [form.read_the_cart(), form.read_the_cart()];
	const [older, newer] = [
		{ lines: [], size: 'L' },
		{ lines: [], size: 'XL' },
	];
	answers[0](older);
	answers[1](newer);
	await Promise.all(reading);

	assert.equal(form.$store.cart.cart, newer);
});

test('the cart is read again while an address is typed: the form stays as it is', async () => {
	const { form } = make_checkout();
	const tell = await watch(form);
	let restored = 0;
	form.restore_state = () => {
		restored += 1;
	};

	await tell('nothing_to_ship', false, false);
	assert.equal(restored, 0);

	await tell('nothing_to_ship', true, false);
	assert.equal(restored, 1, 'nothing left to ship: the page is another one');
});

test('a buyer who leaves the card and comes back while it is drawn finds one set of fields, and keeps it', async () => {
	const { form, seen } = make_checkout();
	form.payment_method = 'Stripe';
	const first = form.prepare_provider_button();
	form.payment_method = 'Transfer Before Shipping';
	const other = form.prepare_provider_button();
	form.payment_method = 'Stripe';
	const second = form.prepare_provider_button();

	await Promise.all([first, other, second]);

	assert.equal(seen.drawn.length, 1);
	assert.equal(form.card_fields_ready, true);
	assert.equal(form.provider_button_loading, false);
});

test('a currency Stripe counts otherwise is charged as the server says', async () => {
	const { form, seen } = make_checkout({
		currency: 'ISK',
		total: 1000,
		embed: { amount: 100000 },
	});
	await choose_card(form);
	assert.equal(seen.drawn[0].options.amount, 1000);

	await form.pay();

	assert.equal(seen.drawn[0].updates.at(-1).amount, 100000);
	assert.equal(seen.calls.at(-1), `go ${PAID}`);
});

test('a price that changed is read again, and nothing is charged', async () => {
	const { form, seen } = make_checkout({
		start_payment: () => {
			const error = new Error('The total changed.');
			error.exc_type = 'CheckoutPriceChangedError';
			throw error;
		},
	});
	await choose_card(form);

	await form.pay();

	assert.deepEqual(seen.confirmed, []);
	assert.ok(seen.calls.includes('refresh'));
	assert.equal(form.busy, false);
});
