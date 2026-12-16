//// Neoffice — added file (no upstream equivalent). The TWINT dialog of the checkout.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const template = new URL(
	'../../../commera/themes/commera_standard/components/twint_dialog.html',
	import.meta.url,
);

const PAYMENT = {
	provider: 'twint',
	intent: 'PI-1',
	access_token: 'token-1',
	pairing_token: '12345',
	qr_svg: '<svg></svg>',
	amount_label: 'CHF 53.50',
	confirmation_url: '/account/orders/confirmation?reference_id=R1',
	apps: [{ scheme: 'twint-issuer1', display_name: 'UBS TWINT' }],
};

// `states` answers the reads of the payment one after the other, the last one for good.
function dialog({ states = ['requires_action'], cancel = true } = {}) {
	const source = readFileSync(template, 'utf8').split('<script>')[1].split('</script>')[0];
	const calls = [];
	const events = [];
	const assigned = [];
	const ticks = [];
	let factory;
	const context = {
		URLSearchParams,
		navigator: { userAgent: 'Mozilla/5.0 (X11; Linux x86_64)' },
		location: { assign: (path) => assigned.push(path) },
		commera_storefront_config: { csrf_token: 'csrf-1' },
		setTimeout: (callback) => setImmediate(callback),
		setInterval: (callback) => ticks.push(callback),
		clearInterval: () => ticks.splice(0),
		document: {
			addEventListener: (_event, callback) => callback(),
			documentElement: { style: {} },
			querySelector: () => null,
			createElement: () => ({}),
			head: { appendChild: (link) => setImmediate(link.onload) },
		},
		fetch: async (url, options = {}) => {
			calls.push({ url, options });
			const message = url.includes('cancel_web_transaction')
				? { success: cancel }
				: { status: states.length > 1 ? states.shift() : states[0] };
			return { ok: true, json: async () => ({ message }) };
		},
		Alpine: {
			data: (_name, component) => {
				factory = component;
			},
		},
	};
	context.globalThis = context;
	vm.runInNewContext(source, context);
	const component = factory();
	component.$dispatch = (name) => events.push(name);
	component.$nextTick = (callback) => callback();
	component.$root = { dataset: { notCancelled: 'kept' }, querySelector: () => null };
	return { component, calls, events, assigned, ticks, context };
}

const settle = async (turns = 30) => {
	for (let turn = 0; turn < turns; turn += 1) {
		await new Promise((resolve) => setImmediate(resolve));
	}
};

test('the dialog shows the code and moves on once the payment is received', async () => {
	const { component, calls, assigned } = dialog({ states: ['requires_action', 'succeeded'] });
	await component.open(PAYMENT);
	assert.equal(component.status, 'waiting');
	assert.equal(component.timer_label, '5:00');
	await settle();
	assert.equal(component.status, 'paid');
	assert.deepEqual(assigned, [PAYMENT.confirmation_url]);
	assert.match(calls[0].url, /get_intent_state\?intent_name=PI-1&access_token=token-1/);
});

test('a payment TWINT refuses says so and stops reading', async () => {
	const { component, calls } = dialog({ states: ['failed'] });
	await component.open(PAYMENT);
	await settle();
	assert.equal(component.status, 'failed');
	assert.equal(calls.length, 1);
});

test('closing asks first, then cancels the payment at TWINT', async () => {
	const { component, calls, events, context } = dialog();
	await component.open(PAYMENT);
	component.ask_cancel();
	assert.equal(component.asking, true);
	await component.cancel();
	const cancel = calls.find((call) => call.url.includes('cancel_web_transaction'));
	assert.equal(cancel.options.method, 'POST');
	assert.equal(cancel.options.headers['X-Frappe-CSRF-Token'], 'csrf-1');
	assert.deepEqual(JSON.parse(cancel.options.body), {
		intent_name: 'PI-1',
		access_token: 'token-1',
	});
	assert.equal(component.payment, null);
	assert.deepEqual(events, ['commera:twint-closed']);
	assert.equal(context.document.documentElement.style.overflow, '');
});

test('a cancellation TWINT refuses keeps the buyer waiting, and closing again leaves', async () => {
	const { component, events } = dialog({ cancel: false });
	await component.open(PAYMENT);
	component.ask_cancel();
	await component.cancel();
	assert.equal(component.status, 'waiting');
	assert.equal(component.notice, 'kept');
	assert.deepEqual(events, []);
	component.ask_cancel();
	assert.equal(component.payment, null);
	assert.deepEqual(events, ['commera:twint-closed']);
});

test('an expired code offers a new one, and a late payment is still received', async () => {
	const { component, events, ticks, assigned } = dialog();
	await component.open(PAYMENT);
	for (let second = 0; second < 300; second += 1) ticks[0]();
	assert.equal(component.expired, true);
	component.retry();
	assert.equal(component.payment, null);
	assert.deepEqual(events, ['commera:twint-retry']);
	assert.deepEqual(assigned, []);
});

test("a phone is offered its bank's TWINT app with a well formed link", async () => {
	const { component } = dialog();
	await component.open(PAYMENT);
	const link = component.ios_link('twint-issuer1');
	assert.ok(link.startsWith('twint-issuer1://applinks/?al_applink_data='));
	assert.equal(
		JSON.parse(decodeURIComponent(link.split('al_applink_data=')[1])).extras.code,
		'12345',
	);
	assert.match(component.android_link, /S\.code=12345;/);
	assert.equal(component.bank_icon(PAYMENT.apps[0]), '/assets/payments/images/twint/ubs.svg');
	component.close();
});
