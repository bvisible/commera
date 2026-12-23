//// Neoffice — added file (no upstream equivalent): the quote of any buyer. `key` is the one of the link in its e-mail.
import { post, post_form } from './request.js';

// `lines` left out: the browser's cart. `proof`: what the guard of a visitor's form adds (guest_form.js).
export function ask(
	{ contact, lines, note, needed_by, po_no, source, file },
	proof = {},
) {
	const answers = {
		contact,
		lines,
		note,
		needed_by,
		po_no,
		source,
		...proof,
	};
	return file
		? post_form('quotes.request_quote', answers, file)
		: post('quotes.request_quote', answers);
}

export function accept(quote_name, key) {
	return post('quotes.accept_quote', { quote_name, key });
}

// `address` typed, or `saved_address`: the name of one of the account. One the quote was not made for comes back as
// `checkout.asked_address`: the shop is asked for a quote that is.
export function set_address({
	quote_name,
	key,
	address,
	billing_address,
	saved_address,
}) {
	return post('quotes.set_quote_address', {
		quote_name,
		key,
		address,
		billing_address,
		saved_address,
	});
}
