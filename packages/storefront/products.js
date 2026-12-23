//// Neoffice — `post` serves notify_when_in_stock, below.
import { get as get_request, post } from './request.js';

export async function get_list({
	brands,
	colors,
	sizes,
	on_sale,
	...filters
} = {}) {
	return get_request('products.get_products', {
		...filters,
		brands: join_values(brands),
		colors: join_values(colors),
		sizes: join_values(sizes),
		on_sale: on_sale ? 1 : undefined,
	});
}

export async function get(handle) {
	return get_request('products.get_product', { handle });
}

//// Neoffice — asks for one e-mail when a sold-out size is back; the shopper is signed in.
export async function notify_when_in_stock(item_code) {
	return post('products.notify_when_in_stock', { item_code });
}

//// Neoffice — what the window of a card needs to choose a size: {product, page}.
export async function get_choice(handle) {
	return get_request('neo_product_cards.get_choice', { handle });
}

//// Neoffice — the products seen on this device, which it names: their cards, then the same drawn.
export async function get_seen(handles, limit) {
	return get_request('neo_product_cards.get_seen', { handles, limit });
}

//// Neoffice — see get_seen.
export async function draw_seen(handles, limit) {
	return get_request('neo_product_cards.draw_seen', { handles, limit });
}

function join_values(values) {
	return Array.isArray(values) ? values.join(',') || undefined : values;
}
