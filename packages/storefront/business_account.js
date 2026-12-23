// //// Neoffice — added file (no upstream equivalent): a visitor's request of a business account.
// The shop's method files it behind the guard of every open form; the Neoffice theme reads the commercial register.
import { protect } from './guest_form.js';
import { get, post } from './request.js';

const THEME_ROOT = '/api/v2/method/neoffice_theme.b2b_requests';
// One of commera/guest_forms.py.
const FORM = 'commera:account';

// Called when the visitor opens the <form>: what it returns sends the answers, with the proof the server asks for.
export function open(form) {
	const guard = protect(form, FORM);
	return {
		send: (fields) =>
			guard.send((proof) =>
				post('business_account.send_request', { ...fields, ...proof }),
			),
	};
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
