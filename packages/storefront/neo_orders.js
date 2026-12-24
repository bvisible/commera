//// Neoffice — added file (no upstream equivalent).
// `commera.orders`: upstream's calls, and ours: a return carries a word and photos, and waits for the store's answer.
import { post } from './request.js';

export * from './orders.js';

// Ours answers under upstream's name: a name exported here wins over the same one of `export *`. Photos are data URLs.
export async function request_return(name, items, { word, photos } = {}) {
	return post('orders.request_return', { name, items, word, photos });
}

export async function cancel_return_request(name, request) {
	return post('orders.cancel_return_request', { name, request });
}
