import { post } from './request.js';

export function apply({ company_name, notes }) {
	return post('wholesale.apply_for_b2b', { company_name, notes });
}

export function set_po_number(po_no, expected_version) {
	return post('wholesale.set_checkout_po_number', { po_no, expected_version });
}

export function request_quote({
	po_no,
	needed_by,
	buyer_note,
	billing_address,
	shipping_address,
} = {}) {
	return post('wholesale.request_quote', {
		po_no,
		needed_by,
		buyer_note,
		billing_address,
		shipping_address,
	});
}

export function start_quote_payment({
	quote_name,
	key, //// Neoffice — of the link that opened the quote
	payment_mode,
	po_no,
	expected_total,
	payment_phone,
	billing_address,
	shipping_address,
}) {
	return post('wholesale.start_quote_payment', {
		quote_name,
		key, //// Neoffice
		payment_mode,
		po_no,
		expected_total,
		payment_phone,
		billing_address,
		shipping_address,
	});
}

//// Neoffice — `key`: of the link that opened the quote
export function decline_quote({ quote_name, key, reason }) {
	return post('wholesale.decline_quote', { quote_name, key, reason });
}
