// //// Neoffice — added file (no upstream equivalent): a visitor's request of a business account leaves with its proof.
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';
import * as business_account from '../business_account.js';
import { add_fake_fetch } from './fake-fetch.js';

const FORM = { addEventListener() {}, append() {}, querySelector: () => null };

async function settle(ms = 0) {
	for (let turn = 0; turn < 20; turn++) await Promise.resolve();
	mock.timers.tick(ms);
	for (let turn = 0; turn < 20; turn++) await Promise.resolve();
}

test('the request goes to the shop, with the token of its own form', async () => {
	mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 });
	globalThis.document = {
		createElement: () => ({
			setAttribute() {},
			remove() {},
			name: '',
			value: '',
		}),
	};
	const calls = add_fake_fetch({
		open_form: {
			body: { data: { token: 'T1', decoy: 'f12', turnstile_site_key: '' } },
		},
		send_request: { body: { data: null } },
	});
	const form = business_account.open(FORM);
	await settle();
	assert.match(calls[0].url, /guest_forms\.open_form\?form=commera%3Aaccount/);
	const sending = form.send({ company_name: 'Maison Exemple SA' });
	await settle(5000);
	await sending;
	const sent = calls.at(-1);
	assert.match(
		sent.url,
		/commera\.api\.storefront\.business_account\.send_request$/,
	);
	assert.equal(sent.options.method, 'POST');
	assert.deepEqual(
		[sent.body.company_name, sent.body.token, sent.body.elapsed, sent.body.f12],
		['Maison Exemple SA', 'T1', '0', ''],
	);
	mock.timers.reset();
});
