//// Neoffice — added file (no upstream equivalent): the fields a provider draws before there is a payment (commera/api/storefront/payment_fields.py).
import { post } from './request.js';

// Of the visitor's cart; an invoice has its own (invoices.js).
export async function open(payment_method) {
	return post('payment_fields.open_fields', { payment_method });
}
