// //// Neoffice — added file (no upstream equivalent): the buyer's side of the partner API, from a theme.
import { get, post } from './request.js';

export function get_access() {
	return get('partner_api.get_partner_access');
}

export function request_access({ use_case, expected_volume, wants_to_send_orders }) {
	return post('partner_api.request_partner_access', {
		use_case,
		expected_volume,
		wants_to_send_orders: wants_to_send_orders ? 1 : 0,
	});
}

// The answer holds the secret of the key, once. A POST, so that no address and no history keeps it.
export function create_key() {
	return post('partner_api.create_partner_key');
}

export function delete_key() {
	return post('partner_api.delete_partner_key');
}
