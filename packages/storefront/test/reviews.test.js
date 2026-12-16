// //// Neoffice — added file (no upstream equivalent): the reviews of a product from a theme.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { list, submit, update } from '../reviews.js';
import { add_fake_fetch } from './fake-fetch.js';

const ROOT = '/api/v2/method/commera.api.reviews';

test('list reads the next reviews of a product with GET', async () => {
	const page = { reviews: [], total: 12 };
	const calls = add_fake_fetch({ get_reviews: { body: { data: page } } });
	assert.deepEqual(await list('V 1', 10), page);
	assert.equal(calls[0].options.method, 'GET');
	assert.equal(calls[0].url, `${ROOT}.get_reviews?variant=V+1&start=10`);
});

test('submit posts a first review', async () => {
	const calls = add_fake_fetch();
	await submit('V 1', { rating: 4, review_title: 'Good', comment: 'Fits' });
	assert.equal(calls[0].url, `${ROOT}.submit_review`);
	assert.deepEqual(calls[0].body, {
		variant: 'V 1',
		rating: 4,
		review_title: 'Good',
		comment: 'Fits',
	});
});

test('update posts the changes of a review already written', async () => {
	const calls = add_fake_fetch();
	await update('R-1', { rating: 2, review_title: '', comment: 'Broke' });
	assert.equal(calls[0].url, `${ROOT}.update_review`);
	assert.deepEqual(calls[0].body, {
		name: 'R-1',
		rating: 2,
		review_title: '',
		comment: 'Broke',
	});
});
