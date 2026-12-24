// //// Neoffice — added file (no upstream equivalent): the catalogues a reseller makes of the shop's products, from a theme.
import { get, post } from './request.js';

const API = 'reseller_catalogues';

export function clean_logo(image) {
	return post(`${API}.clean_catalogue_logo`, { image });
}

// `image` is the data address of a new logo; without it, and unless `remove_logo`, the saved one stays.
export function preview_brand(values, { image, remove_logo } = {}) {
	return post(`${API}.preview_catalogue_brand`, {
		values,
		image,
		remove_logo: remove_logo ? 1 : 0,
	});
}

export function save_brand(values, { image, remove_logo } = {}) {
	return post(`${API}.save_catalogue_brand`, {
		values,
		image,
		remove_logo: remove_logo ? 1 : 0,
	});
}

function to_margins({ percent, rounding, with_vat, rules }) {
	return {
		percent,
		rounding,
		with_vat: with_vat ? 1 : 0,
		rules: rules.map(({ kind, target, percent }) => ({
			kind,
			target,
			percent,
		})),
	};
}

export function price_examples(margins) {
	return post(`${API}.price_catalogue_examples`, to_margins(margins));
}

export function save_margins(margins) {
	return post(`${API}.save_catalogue_margins`, to_margins(margins));
}

export function search_products(text) {
	return get(`${API}.search_catalogue_products`, { text });
}

// `chosen`: { categories, brands, products, removed }, four lists of names.
export function read_choice(chosen, shown) {
	return post(`${API}.read_catalogue_choice`, { chosen, shown });
}

export function preview(title, chosen, options) {
	return post(`${API}.preview_catalogue`, { title, chosen, options });
}

export function make(title, chosen, options) {
	return post(`${API}.make_catalogue`, { title, chosen, options });
}

export function make_again(name) {
	return post(`${API}.make_catalogue_again`, { name });
}

export function get_catalogues() {
	return get(`${API}.get_catalogues`);
}

export function delete_catalogue(name) {
	return post(`${API}.delete_catalogue`, { name });
}

export function get_link(name) {
	return get(`${API}.get_catalogue_link`, { name });
}

export function open_link(name, { days, renew } = {}) {
	return post(`${API}.open_catalogue_link`, {
		name,
		days,
		renew: renew ? 1 : 0,
	});
}

export function close_link(name) {
	return post(`${API}.close_catalogue_link`, { name });
}

export function send(name, { to, message }) {
	return post(`${API}.send_catalogue`, { name, to, message });
}

// The answer holds the address of the feed, once. A POST, so that no address and no history keeps it.
export function make_feed(title, chosen, options) {
	return post(`${API}.make_catalogue_feed`, { title, chosen, options });
}

export function get_feeds() {
	return get(`${API}.get_catalogue_feeds`);
}

export function refresh_feed(name) {
	return post(`${API}.refresh_catalogue_feed`, { name });
}

export function change_feed_address(name) {
	return post(`${API}.change_catalogue_feed_address`, { name });
}

export function delete_feed(name) {
	return post(`${API}.delete_catalogue_feed`, { name });
}
