import { StorefrontError, get } from './request.js';

export async function get_typeahead(query, limit) {
	return get('search.get_typeahead', { query, limit });
}

export async function get_recommendations(handle, limit) {
	if (!handle) {
		throw new StorefrontError('A product handle is required.');
	}
	return get('search.get_recommendations', { handle, limit });
}

// //// Neoffice — what is often bought with the cart (commera/api/storefront/neo_cart_suggestions.py).
export async function get_cart_suggestions(handles, limit) {
	return get('neo_cart_suggestions.get_cart_suggestions', { handles, limit });
}
