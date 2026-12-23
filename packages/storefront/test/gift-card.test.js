//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/gift_card.js',
	import.meta.url,
);
const FRAMES = [
	{ amount: 50, title: 'Gift card, CHF 50.00', drawing: '<path d="M10 20"/>', words: 'CHF 50.00' },
	{ amount: 100, title: 'Gift card, CHF 100.00', drawing: '<path d="M30 40"/>', words: 'CHF 100.00' },
];

function load_script(globals = {}) {
	const context = {
		clearTimeout() {},
		setTimeout() {},
		encodeURIComponent,
		extend_component: (form, more) =>
			Object.defineProperties(form, Object.getOwnPropertyDescriptors(more)),
		...globals,
	};
	vm.createContext(context);
	vm.runInContext(readFileSync(SCRIPT, 'utf8'), context);
	return context;
}

function open_page(globals = {}) {
	const added = [];
	const timers = [];
	const asked = [];
	const context = load_script({
		setTimeout: (work) => timers.push(work),
		clearTimeout: (id) => delete timers[id - 1],
		commera: {
			gift_card: {
				async get_frame(amount) {
					asked.push(amount);
					return { ...FRAMES[0], amount };
				},
			},
		},
		...globals,
	});
	const form = {
		currency: 'CHF',
		gift_amount: 50,
		gift_custom: false,
		$root: { querySelector: () => null },
		$refs: {},
		async add_to_cart() {
			added.push({ amount: this.gift_amount, custom: this.gift_custom });
		},
	};
	const page = context.gift_card_page(form, { frames: FRAMES, min: 10, max: 500 });
	return { page, added, asked, run_timers: () => timers.splice(0).forEach((work) => work?.()) };
}

test('an amount reads as a buyer writes it, and nothing else does', () => {
	const { read_amount } = load_script();
	const written = {
		75: 75,
		'75.5': 75.5,
		'75,50': 75.5,
		"1'250": 1250,
		'1 250.00': 1250,
		'1\u00a0250': 1250,
	};
	for (const [text, amount] of Object.entries(written)) assert.equal(read_amount(text), amount);
	for (const text of ['', 'abc', '-20', '75.555', '1.2.3', '20 francs']) assert.equal(read_amount(text), null);
});

test('one drawing goes to the next number by number', () => {
	const { get_drawing_between } = load_script();
	assert.equal(get_drawing_between('M10 20', 'M30 40', 0.5), 'M20 30');
	assert.equal(get_drawing_between('M10 20', 'M30 40', 1), 'M30 40');
	assert.equal(get_drawing_between('M10', 'M30 40', 0.5), 'M30 40', 'other shapes: straight to the end');
});

test('the price follows the amount chosen, listed or typed', () => {
	const { page } = open_page();
	assert.equal(page.price, 50);
	page.choose(100);
	assert.equal(page.price, 100);
	assert.ok(page.is_chosen(100));
	page.typed = '75';
	page.type();
	assert.equal(page.price, 75);
	assert.ok(!page.is_chosen(75), 'no listed amount stays lit under a typed one');
	page.typed = '';
	page.type();
	assert.equal(page.price, 50, 'an emptied field goes back to the amount the page opened on');
});

test('a typed amount asks for its drawing once, a listed one never', async () => {
	const { page, asked, run_timers } = open_page();
	page.typed = '7';
	page.type();
	page.typed = '75';
	page.type();
	run_timers();
	page.typed = '100';
	page.type();
	run_timers();
	assert.deepEqual(asked, [75]);
});

test('an amount outside the limits is refused and never reaches the cart', async () => {
	for (const typed of ['5', '501', 'abc']) {
		const { page, added } = open_page();
		page.typed = typed;
		page.type();
		await page.add_to_cart();
		assert.ok(page.refused, typed);
		assert.equal(page.price, null, 'a refused amount has no price beside it');
		assert.deepEqual(added, []);
	}
	const { page, added } = open_page();
	page.typed = '75,50';
	page.type();
	await page.add_to_cart();
	assert.deepEqual(added, [{ amount: 75.5, custom: true }]);
});

test('a card without a listed amount waits for one', async () => {
	const { page, added } = open_page();
	page.gift_amount = null;
	await page.add_to_cart();
	assert.ok(page.refused);
	assert.deepEqual(added, []);
});

test('the code is copied, or selected where the browser refuses', async () => {
	const copied = [];
	const { gift_card_actions } = load_script({
		navigator: { clipboard: { writeText: async (text) => copied.push(text) } },
	});
	const buttons = gift_card_actions();
	await buttons.copy('KDNR-7WQ4-HT2M');
	assert.deepEqual(copied, ['KDNR-7WQ4-HT2M']);
	assert.ok(buttons.copied);

	const selected = [];
	const refused = load_script({
		navigator: { clipboard: { writeText: async () => Promise.reject(new Error('refused')) } },
		getSelection: () => ({ selectAllChildren: (element) => selected.push(element) }),
	}).gift_card_actions();
	refused.$root = { querySelector: (selector) => selector };
	await refused.copy('KDNR-7WQ4-HT2M');
	assert.deepEqual(selected, ['[data-code]']);
	assert.ok(!refused.copied);
});

test('a card is sent on by the phone, or by a message in the mail', async () => {
	const message = { subject: 'A gift card for you', text: 'Its code: AB & CD\nhttps://shop.example.test' };
	const shared = [];
	await load_script({ navigator: { share: async (content) => shared.push(content) } })
		.gift_card_actions()
		.forward(message);
	assert.equal(shared[0].title, message.subject);
	assert.equal(shared[0].text, message.text);

	const context = load_script({ navigator: {}, location: { href: '' } });
	await context.gift_card_actions().forward(message);
	const link = new URL(context.location.href);
	assert.equal(link.protocol, 'mailto:');
	assert.equal(link.searchParams.get('subject'), message.subject);
	assert.equal(link.searchParams.get('body'), message.text);
});
