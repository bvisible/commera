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

function join_values(values) {
	return Array.isArray(values) ? values.join(',') || undefined : values;
}
