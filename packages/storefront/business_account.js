// //// Neoffice — added file (no upstream equivalent): a visitor's request of a business account.
// The Neoffice theme files the request for the shop's team and looks the company up in the commercial register.
import { get, post } from './request.js';

const THEME_ROOT = '/api/v2/method/neoffice_theme.b2b_requests';

export function submit_request(fields) {
	return post('submit_account_request', fields, THEME_ROOT);
}

export function search_company(term) {
	return get('search_company', { term }, THEME_ROOT);
}

export function company_details(uid) {
	return get('company_details', { uid }, THEME_ROOT);
}

export function lookup_pincode(pincode) {
	return get('lookup_pincode', { pincode }, THEME_ROOT);
}
