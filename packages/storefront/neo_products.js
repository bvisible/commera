//// Neoffice — added file (no upstream equivalent).
// `commera.products`: upstream's calls, and the ones only our shop has.
import { get as get_request, post } from './request.js';

export * from './products.js';

// Asks for one e-mail when a sold-out size is back; the shopper is signed in.
export async function notify_when_in_stock(item_code) {
	return post('products.notify_when_in_stock', { item_code });
}

// What the window of a card needs to choose a size: {product, page}.
export async function get_choice(handle) {
	return get_request('neo_product_cards.get_choice', { handle });
}

// The products seen on this device, which it names: their cards, then the same drawn.
export async function get_seen(handles, limit) {
	return get_request('neo_product_cards.get_seen', { handles, limit });
}

export async function draw_seen(handles, limit) {
	return get_request('neo_product_cards.draw_seen', { handles, limit });
}
