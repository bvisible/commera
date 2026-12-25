//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { post } from '../request.js';
import { add_fake_fetch } from './fake-fetch.js';

const NBSP = '\u00a0';

// Each `sent` is what `clean_html` of Frappe 16 answers for the words: nh3 writes four characters as entities.
const REFUSALS = [
	[
		'a non-breaking space, as French sets one before a colon',
		'Too many&nbsp;: 2 are left',
		`Too many${NBSP}: 2 are left`,
	],
	['an ampersand', 'Fromages &amp; Cie is closed', 'Fromages & Cie is closed'],
	['a comparison', 'Ask for &lt; 5 or &gt; 9', 'Ask for < 5 or > 9'],
];

for (const [what, sent, read] of REFUSALS) {
	test(`a refusal is read as it was written: ${what}`, async () => {
		for (const body of [
			{ errors: [{ message: sent }] },
			{ errors: [{}], messages: [{ message: sent }] },
		]) {
			add_fake_fetch({ add_lines: { status: 417, body } });
			await assert.rejects(post('cart.add_lines', { lines: [] }), {
				message: read,
			});
		}
	});
}

test('an entity that was itself written is decoded once, and makes no tag', async () => {
	add_fake_fetch({
		add_lines: {
			status: 417,
			body: { errors: [{ message: '<b>Type</b> &amp;nbsp; or &lt;b&gt;' }] },
		},
	});
	await assert.rejects(post('cart.add_lines', { lines: [] }), {
		message: 'Type &nbsp; or <b>',
	});
});
