//// Neoffice — added file (no upstream equivalent): an invoice paid from the account (commera/api/storefront/invoices.py).
import { get as get_request, post } from './request.js';

export async function get(name) {
	return get_request('invoices.get', { name });
}

export async function open_fields(name, payment_method) {
	return post('invoices.open_fields', { name, payment_method });
}

export async function start_payment({
	name,
	payment_method,
	expected_total,
	draws_payment_form,
}) {
	return post('invoices.start_payment', {
		name,
		payment_method,
		expected_total,
		draws_payment_form,
	});
}

export async function get_payment(name, reference_id) {
	return post('invoices.get_payment', { name, reference_id });
}
