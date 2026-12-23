// //// Neoffice — added file (no upstream equivalent): what a visitor's form joins to its answers.
import assert from 'node:assert/strict';
import { beforeEach, mock, test } from 'node:test';
import { protect } from '../guest_form.js';
import { add_fake_fetch } from './fake-fetch.js';

const FORM = 'commera:question';
let element;
let calls;

class Field {
	constructor(tag) {
		Object.assign(this, { tag, value: '', children: [], listeners: {} });
	}
	setAttribute(name, value) {
		this[name] = value;
	}
	addEventListener(type, listener) {
		this.listeners[type] = listener;
	}
	append(node) {
		this.children.push(node);
		node.parent = this;
	}
	before(node) {
		this.placed_before = node;
	}
	remove() {
		this.parent.children = this.parent.children.filter(
			(child) => child !== this,
		);
	}
	querySelector() {
		return this.button ?? null;
	}
}

function answer(opened) {
	return {
		open_form: { body: { data: { turnstile_site_key: '', ...opened } } },
	};
}

// Lets what already answered go on, then moves the clock.
async function pass(ms = 0) {
	for (let turn = 0; turn < 20; turn++) await Promise.resolve();
	mock.timers.tick(ms);
	for (let turn = 0; turn < 20; turn++) await Promise.resolve();
}

beforeEach(() => {
	mock.timers.reset();
	mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 });
	globalThis.document = {
		createElement: (tag) => new Field(tag),
		head: new Field('head'),
	};
	globalThis.turnstile = undefined;
	element = new Field('form');
	calls = add_fake_fetch(answer({ token: 'T1', decoy: 'f12' }));
});

test('the form takes its token when it opens, and shows a script a field a person never sees', async () => {
	protect(element, FORM);
	await pass();
	assert.match(calls[0].url, /guest_forms\.open_form\?form=commera%3Aquestion/);
	const [decoy] = element.children;
	assert.equal(decoy.name, 'f12');
	assert.equal(decoy.tabIndex, -1);
	// before the start of the line: at the left of a page in Arabic, the page scrolls to it and shows nothing
	assert.match(decoy.style, /inset-inline-start:-9999px/);
	assert.doesNotMatch(decoy.style, /(^|;)(left|right):/);
});

test('the answers leave with the token, the typing time and the field of the script', async () => {
	const guard = protect(element, FORM);
	await pass(1000);
	element.listeners.input();
	await pass(9000);
	const sent = guard.send(async (proof) => proof);
	await pass();
	assert.deepEqual(await sent, {
		token: 'T1',
		elapsed: '9000',
		captcha: '',
		f12: '',
	});
});

test('a visitor who types faster than the token ages waits, and is not held back', async () => {
	const guard = protect(element, FORM);
	await pass(1000);
	let proof = null;
	const sent = guard.send(async (given) => {
		proof = given;
	});
	await pass(2900);
	assert.equal(proof, null);
	await pass(200);
	await sent;
	assert.equal(proof.token, 'T1');
});

test('a refused sending takes a new token, and never says it typed longer than that token has existed', async () => {
	const guard = protect(element, FORM);
	await pass(1000);
	element.listeners.input();
	await pass(60_000);
	add_fake_fetch(answer({ token: 'T2', decoy: 'f34' }));
	const refused = guard.send(async () => {
		throw new Error('This is not an email address');
	});
	await assert.rejects(Promise.all([refused, pass()]), /not an email/);
	await pass(5000);
	const sent = guard.send(async (proof) => proof);
	await pass();
	assert.deepEqual(await sent, {
		token: 'T2',
		elapsed: '5000',
		captcha: '',
		f34: '',
	});
	assert.deepEqual(
		element.children.map((field) => field.name),
		['f34'],
	);
});

test('an old token is renewed before it is refused', async () => {
	const guard = protect(element, FORM);
	await pass(25 * 60 * 1000);
	calls = add_fake_fetch(answer({ token: 'T2', decoy: 'f34' }));
	const sent = guard.send(async (proof) => proof.token);
	await pass();
	await pass(5000);
	assert.equal(await sent, 'T2');
	assert.deepEqual(
		element.children.map((field) => field.name),
		['f34'],
	);
});

test('a token that could not be taken is said when the form is sent, not before', async () => {
	add_fake_fetch({
		open_form: { status: 429, body: { errors: [{ message: 'Too many' }] } },
	});
	const guard = protect(element, FORM);
	await pass();
	await assert.rejects(
		Promise.all([guard.send(async () => 'sent'), pass()]),
		/Too many/,
	);
});

test("Cloudflare's check is drawn above the button when the site asks for it, and its answer is sent", async () => {
	element.button = new Field('button');
	const reset = mock.fn();
	globalThis.turnstile = {
		render: (box, { sitekey }) => `${sitekey}-widget`,
		getResponse: (id) => `answer of ${id}`,
		reset,
	};
	add_fake_fetch(
		answer({ token: 'T1', decoy: 'f12', turnstile_site_key: 'public' }),
	);
	const guard = protect(element, FORM);
	await pass(5000);
	assert.equal(element.button.placed_before.tag, 'div');
	const sent = guard.send(async (proof) => proof.captcha);
	await pass();
	assert.equal(await sent, 'answer of public-widget');
	assert.deepEqual(reset.mock.calls[0].arguments, ['public-widget']);
});

test('without Cloudflare the form still goes', async () => {
	add_fake_fetch(
		answer({ token: 'T1', decoy: 'f12', turnstile_site_key: 'public' }),
	);
	const guard = protect(element, FORM);
	await pass();
	document.head.children[0].onerror();
	await pass(5000);
	const sent = guard.send(async (proof) => proof);
	await pass();
	assert.equal((await sent).captcha, '');
});
