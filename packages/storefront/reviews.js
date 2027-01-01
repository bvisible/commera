//// Neoffice — added file (no upstream equivalent): the reviews of a product from a theme.
import { get, post } from './request.js';

// The reviews live beside the storefront API (commera/api/storefront/reviews.py), not under it.
const ROOT = '/api/v2/method/commera.api';

export async function list(variant, start = 0) {
	return get('reviews.get_reviews', { variant, start }, ROOT);
}

export async function submit(variant, { rating, review_title, comment }) {
	return post(
		'reviews.submit_review',
		{ variant, rating, review_title, comment },
		ROOT,
	);
}

export async function update(name, { rating, review_title, comment }) {
	return post(
		'reviews.update_review',
		{ name, rating, review_title, comment },
		ROOT,
	);
}
