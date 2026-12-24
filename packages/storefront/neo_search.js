//// Neoffice — added file (no upstream equivalent).
// `commera.search`: upstream's calls, and the ones only our shop has.
import { get } from './request.js';

export * from './search.js';

// What is often bought with the cart (commera/api/storefront/neo_cart_suggestions.py).
export async function get_cart_suggestions(handles, limit) {
	return get('neo_cart_suggestions.get_cart_suggestions', { handles, limit });
}
