// //// Neoffice — added file (no upstream equivalent): a question about a product, from its page to the shop.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { beforeEach, mock, test } from 'node:test';
import vm from 'node:vm';
import * as questions from '../questions.js';
import { add_fake_fetch } from './fake-fetch.js';

const SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/product_question.js',
	import.meta.url,
);
const PRODUCT = { id: 'P1', price: 24, currency: 'CHF', is_sized: true };
const PERSON = { full_name: 'Alex Morand', email: 'alex@example.com' };

const make_field = () => ({
	setAttribute() {},
	remove() {},
	name: '',
	value: '',
});
const FORM = { addEventListener() {}, append() {}, querySelector: () => null };

async function settle(ms = 0) {
	for (let turn = 0; turn < 20; turn++) await Promise.resolve();
	mock.timers.tick(ms);
	for (let turn = 0; turn < 20; turn++) await Promise.resolve();
}

// The panel as Alpine runs it: its getters read the panel itself.
function open_panel(ask = async () => {}) {
	const opened = [];
	const context = vm.createContext({
		commera: {
			questions: {
				open: (form) => {
					opened.push(form);
					return { ask };
				},
			},
			format: { money_text: (amount, currency) => `${currency} ${amount}.00` },
		},
	});
	vm.runInContext(readFileSync(SCRIPT, 'utf8'), context);
	const panel = context.product_question({ product: PRODUCT, person: PERSON });
	panel.$refs = { form: FORM };
	return { panel, opened };
}

beforeEach(() => {
	mock.timers.reset();
	mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 });
	globalThis.document = { createElement: make_field };
});

test('the answers leave with the proof of the page', async () => {
	const calls = add_fake_fetch({
		open_form: {
			body: { data: { token: 'T1', decoy: 'f12', turnstile_site_key: '' } },
		},
	});
	const asking = questions.open(FORM).ask({ product: 'P1', question: 'Why?' });
	await settle(4000);
	await asking;
	const { method, body, options } = calls.at(-1);
	assert.equal(method, 'ask');
	assert.equal(options.method, 'POST');
	assert.deepEqual(body, {
		product: 'P1',
		question: 'Why?',
		token: 'T1',
		elapsed: '0',
		captcha: '',
		f12: '',
	});
});

test('the panel is about the size chosen on the page, at its price', () => {
	const { panel } = open_panel();
	panel.open({ id: 'P1-1L', title: '1 litre', price: 24 });
	assert.equal(panel.about, '1 litre · CHF 24.00');
	panel.open({ id: 'P1-2L', title: '2 litres', price: null });
	assert.equal(panel.about, '2 litres');
	panel.open();
	assert.equal(panel.about, 'CHF 24.00');
});

test('a question is sent once, then the panel says where the answer arrives', async () => {
	const sent = [];
	const { panel, opened } = open_panel(async (answers) => sent.push(answers));
	panel.open({ id: 'P1-1L', title: '1 litre', price: 24 });
	panel.form.question = 'Does it float?';
	await Promise.all([panel.send(), panel.send()]);
	await panel.send();
	assert.equal(sent.length, 1);
	assert.equal(sent[0].item_code, 'P1-1L');
	assert.equal(sent[0].email, 'alex@example.com');
	assert.equal(panel.sent_to, 'alex@example.com');
	panel.close();
	panel.open();
	assert.equal(panel.sent, false);
	assert.equal(panel.form.question, '');
	assert.equal(opened.length, 1, 'the form is guarded once');
});

test('a refusal is said and what was typed stays', async () => {
	const { panel } = open_panel(async () => {
		throw new Error('Please give a valid email address');
	});
	panel.open();
	panel.form.question = 'Does it float?';
	await panel.send();
	assert.equal(panel.error, 'Please give a valid email address');
	assert.equal(panel.form.question, 'Does it float?');
	assert.equal(panel.sent, false);
	assert.equal(panel.busy, false);
});
