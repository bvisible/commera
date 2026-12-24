//// Neoffice — added file (no upstream equivalent): what the buyer reads around the payment.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const theme = new URL('../../../commera/themes/commera_standard/', import.meta.url);
const ours = new URL('../../../commera/theme_overlay/commera_standard/', import.meta.url);
const page = (path, folder = ours) => readFileSync(new URL(path, folder), 'utf8');

test('the confirmation names cash on delivery, not its code', () => {
	const tag = page('pages/account/orders/confirmation.html').match(/<bdi[^>]*x-text="([^"]*payment_mode[^"]*)"[^>]*>/);
	// The template renders the names of the modes it knows into `data-names` (a JSON map); any other mode is shown as it is.
	const names = JSON.stringify({ COD: 'Cash on delivery' });
	const shown = (payment_mode) =>
		new Function('details', '$el', `return ${tag[1]}`)({ payment_mode }, { dataset: { names } });

	assert.equal(shown('COD'), 'Cash on delivery');
	assert.equal(shown('TWINT'), 'TWINT');
	assert.match(tag[0], /data-names="\{\{ \{'COD': _\('Cash on Delivery'\)/);
});

test('a payment refusal leaves when another method is chosen', () => {
	const radio = page('components/payment_methods.html', theme).match(/<input type="radio" name="payment_method"[^>]*>/)[0];
	const handler = radio.match(/@change="([^"]*)"/)?.[1] ?? '';
	const state = { error: 'The payment could not be started.' };

	new Function('state', `with (state) { ${handler} }`)(state);

	assert.equal(state.error, '');
});

test('an order is not called by the word for a sorting order', () => {
	for (const path of ['pages/account/orders/confirmation.html', 'pages/account/orders/detail.html']) {
		assert.ok(!page(path).includes('_("Order")'), path);
		assert.ok(page(path).includes('_("Order", context="Shop order")'), path);
	}
});
