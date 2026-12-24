// //// Neoffice — added file (no upstream equivalent)
// A Swiss address form: GeoAdmin suggestions for the street, the canton from a list, the number apart.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const STARTER_SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);

const CANTONS = { GE: 'Geneve', VD: 'Vaud', ZH: 'Zurich' };
const SWISS = { house_number: true, cantons: CANTONS };

const MIDI = {
	attrs: {
		origin: 'address',
		label: 'Rue du Midi 10 <b>1003 Lausanne</b>',
		detail: 'rue du midi 10 1003 lausanne 5586 lausanne ch vd',
	},
};

// The page the script runs in. Its timers run when the test says so; its fetch answers with `results`.
function load_page(results = []) {
	const components = {};
	const listeners = {};
	const calls = [];
	const timers = [];
	const context = {
		addEventListener() {},
		document: {
			addEventListener(name, listener) {
				listeners[name] = listener;
			},
		},
		Alpine: {
			store() {},
			data(name, component) {
				components[name] = component;
			},
		},
		URLSearchParams,
		setTimeout(callback) {
			timers.push(callback);
			return timers.length;
		},
		clearTimeout(id) {
			timers[id - 1] = null;
		},
		async fetch(url, options) {
			calls.push({ url, options });
			return { ok: true, json: async () => ({ results }) };
		},
	};
	vm.createContext(context);
	vm.runInContext(readFileSync(STARTER_SCRIPT, 'utf8'), context);
	// //// Neoffice — ours, laid over it as the page loads them
	vm.runInContext(
		readFileSync(new URL('neo_storefront.js', STARTER_SCRIPT), 'utf8'),
		context,
	);
	listeners['alpine:init']();
	const run_timers = async () => {
		for (const timer of timers.splice(0)) {
			await timer?.();
		}
	};
	return { context, components, calls, run_timers };
}

test('a register address gives its street, number, NPA, locality and canton', () => {
	const { context } = load_page();
	assert.deepEqual(
		{ ...context.parse_geoadmin_address(MIDI, CANTONS) },
		{
			street: 'Rue du Midi',
			house_number: '10',
			pincode: '1003',
			city: 'Lausanne',
			state: 'Vaud',
			text: 'Rue du Midi 10, 1003 Lausanne',
		},
	);
});

test('a house number with a dot or a letter stays whole, and a canton the list lacks stays empty', () => {
	const { context } = load_page();
	const dotted = context.parse_geoadmin_address(
		{
			attrs: {
				origin: 'address',
				label: 'Rue de Zurich 5.1 <b>1201 Genève</b>',
				detail: 'x ch ge',
			},
		},
		CANTONS,
	);
	assert.deepEqual(
		[dotted.street, dotted.house_number, dotted.state],
		['Rue de Zurich', '5.1', 'Geneve'],
	);
	const lettered = context.parse_geoadmin_address(
		{
			attrs: {
				origin: 'address',
				label: 'Bahnhofstrasse 12a <b>8001 Zürich</b>',
				detail: 'x ch xx',
			},
		},
		CANTONS,
	);
	assert.deepEqual(
		[lettered.street, lettered.house_number, lettered.state],
		['Bahnhofstrasse', '12a', ''],
	);
	const numbered = context.parse_geoadmin_address(
		{
			attrs: {
				origin: 'address',
				label: 'Avenue du 14 Avril 3 <b>1020 Renens VD</b>',
			},
		},
		CANTONS,
	);
	assert.deepEqual(
		[numbered.street, numbered.house_number],
		['Avenue du 14 Avril', '3'],
	);
});

test('only an address of the register is a suggestion', () => {
	const { context } = load_page();
	assert.equal(
		context.parse_geoadmin_address(
			{ attrs: { origin: 'zipcode', label: '1003 Lausanne' } },
			CANTONS,
		),
		null,
	);
	assert.equal(
		context.parse_geoadmin_address(
			{ attrs: { origin: 'address', label: 'no locality' } },
			CANTONS,
		),
		null,
	);
	assert.equal(context.parse_geoadmin_address({}, CANTONS), null);
});

test('the street joins its number once, whatever the field already holds', () => {
	const { context } = load_page();
	assert.equal(context.join_street('Rue du Midi', '10'), 'Rue du Midi 10');
	assert.equal(context.join_street('Rue du Midi 10', '10'), 'Rue du Midi 10');
	assert.equal(context.join_street(' Rue du Midi ', ''), 'Rue du Midi');
	assert.equal(context.join_street('', '10'), '10');
});

test('a canton typed as a code or with its accents is the listed one', () => {
	const { context } = load_page();
	assert.equal(context.canton_name(SWISS, 'VD'), 'Vaud');
	assert.equal(context.canton_name(SWISS, 'Genève'), 'Geneve');
	assert.equal(context.canton_name(SWISS, 'Zürich'), 'Zurich');
	assert.equal(context.canton_name(SWISS, 'Atlantis'), 'Atlantis');
	assert.equal(context.canton_name(SWISS, ''), '');
	assert.equal(context.canton_name(null, 'Genève'), 'Genève');
});

test('typing a Swiss street asks the register once, with nothing else, and lists the answers', async () => {
	const { context, calls, run_timers } = load_page([
		MIDI,
		{ attrs: { origin: 'zipcode', label: '1003 Lausanne' } },
	]);
	const geo = context.blank_geo();
	const form = {
		country: 'Switzerland',
		address_line1: 'Rue du Mi',
		city: '',
		pincode: '',
		state: '',
	};

	context.geo_input(geo, SWISS, form);
	assert.equal(
		calls.length,
		0,
		'nothing leaves the browser before the shopper pauses',
	);
	await run_timers();

	assert.equal(calls.length, 1);
	const url = new URL(calls[0].url);
	assert.equal(
		url.origin + url.pathname,
		'https://api3.geo.admin.ch/rest/services/api/SearchServer',
	);
	assert.deepEqual([...url.searchParams.keys()].sort(), [
		'limit',
		'origins',
		'searchText',
		'type',
	]);
	assert.equal(url.searchParams.get('searchText'), 'Rue du Mi');
	assert.equal(url.searchParams.get('origins'), 'address');
	assert.equal(url.searchParams.get('type'), 'locations');
	assert.equal(calls[0].options.credentials, 'omit');
	assert.equal(calls[0].options.referrerPolicy, 'no-referrer');
	assert.equal(geo.open, true);
	assert.deepEqual(
		geo.items.map((item) => item.text),
		['Rue du Midi 10, 1003 Lausanne'],
	);
});

test('no request leaves for a short text, another country or no Swiss form', async () => {
	const { context, calls, run_timers } = load_page([MIDI]);
	const geo = context.blank_geo();

	context.geo_input(geo, SWISS, {
		country: 'Switzerland',
		address_line1: 'Ru',
	});
	context.geo_input(geo, SWISS, {
		country: 'France',
		address_line1: 'Rue du Midi',
	});
	context.geo_input(geo, null, {
		country: 'Switzerland',
		address_line1: 'Rue du Midi',
	});
	await run_timers();

	assert.equal(calls.length, 0);
	assert.equal(geo.open, false);
});

test('a failed or late answer shows nothing and never an error', async () => {
	const failing = load_page();
	failing.context.fetch = async () => {
		throw new Error('offline');
	};
	const geo = failing.context.blank_geo();
	failing.context.geo_input(geo, SWISS, {
		country: 'Switzerland',
		address_line1: 'Rue du Midi',
	});
	await failing.run_timers();
	assert.equal(geo.open, false);

	const { context, run_timers } = load_page([MIDI]);
	const late = context.blank_geo();
	context.geo_input(late, SWISS, {
		country: 'Switzerland',
		address_line1: 'Rue du Midi',
	});
	const pending = run_timers();
	context.geo_close(late); // the shopper left the field before the answer came
	await pending;
	assert.equal(late.open, false);
});

test('picking a suggestion fills the street, the number apart, the NPA, the locality and the canton', () => {
	const { context } = load_page();
	const geo = context.blank_geo();
	const item = context.parse_geoadmin_address(MIDI, CANTONS);
	const form = {
		country: 'Switzerland',
		address_line1: 'Rue du Mi',
		house_number: '',
		city: '',
		pincode: '',
		state: '',
	};

	context.geo_pick(geo, SWISS, form, item);

	assert.deepEqual(
		{ ...form },
		{
			country: 'Switzerland',
			address_line1: 'Rue du Midi',
			house_number: '10',
			city: 'Lausanne',
			pincode: '1003',
			state: 'Vaud',
		},
	);
	assert.equal(geo.open, false);
});

test('on a site that keeps no number field the street line takes the number', () => {
	const { context } = load_page();
	const item = context.parse_geoadmin_address(MIDI, CANTONS);
	const form = {
		country: 'Switzerland',
		address_line1: 'Rue du Mi',
		state: '',
	};

	context.geo_pick(
		context.blank_geo(),
		{ house_number: false, cantons: CANTONS },
		form,
		item,
	);

	assert.equal(form.address_line1, 'Rue du Midi 10');
	assert.equal('house_number' in form, false);
});

test('the arrow keys walk the suggestions and return picks the marked one', () => {
	const { context } = load_page();
	const geo = context.blank_geo();
	const item = context.parse_geoadmin_address(MIDI, CANTONS);
	Object.assign(geo, { items: [item, item], open: true });
	const form = {
		country: 'Switzerland',
		address_line1: 'Rue',
		house_number: '',
	};
	const event = {
		prevented: false,
		preventDefault() {
			this.prevented = true;
		},
	};

	context.geo_enter(geo, SWISS, form, event);
	assert.equal(
		event.prevented,
		false,
		'nothing marked: return submits the form',
	);

	context.geo_move(geo, -1);
	assert.equal(geo.active, 1);
	context.geo_move(geo, 1);
	assert.equal(geo.active, 0);
	context.geo_enter(geo, SWISS, form, event);
	assert.equal(event.prevented, true);
	assert.equal(form.address_line1, 'Rue du Midi');
});

test('the account form of a Swiss address names its canton from the list and starts with an empty number', () => {
	const { components } = load_page();
	const book = components.address_book([], null, 'Switzerland');
	book.swiss = SWISS;

	book.edit();
	assert.equal(book.form.country, 'Switzerland');
	assert.equal(book.form.house_number, '');
	assert.equal(book.swiss_form, true);

	book.edit({
		name: 'ADDR-1',
		country: 'Switzerland',
		state: 'Genève',
		house_number: '7',
	});
	assert.equal(book.form.state, 'Geneve');
	assert.equal(book.form.house_number, '7');

	book.edit({ name: 'ADDR-2', country: 'France', state: 'Paris' });
	assert.equal(book.swiss_form, false);
	assert.equal(book.form.state, 'Paris');
});

test('without the key the account form is the plain one', () => {
	const { components } = load_page();
	const book = components.address_book([], null, 'Switzerland');

	book.edit({ name: 'ADDR-1', country: 'Switzerland', state: 'Genève' });

	assert.equal(book.swiss_form, false);
	assert.equal(book.form.state, 'Genève');
	assert.equal('house_number' in book.form, false);
});

test('the checkout sends the street and its number as one line, and no number field', () => {
	const { context } = load_page();
	const make = (swiss) =>
		context.checkout({
			saved_addresses: [],
			saved_countries: {},
			country: 'Switzerland',
			is_guest: false,
			pickup_titles: {},
			market_switches: { countries: {}, markets: {} },
			phone_countries: [
				{ name: 'Switzerland', title: 'Switzerland', code: 'ch', isd: '+41' },
			],
			default_address_format: {
				states: [],
				state_label: 'State',
				postcode_label: 'Postcode',
			},
			swiss,
		});
	const fill = (form) => {
		Object.assign(form.forms.shipping, {
			address_line1: 'Rue du Midi',
			house_number: '10',
			phone: '0213110000',
		});
		return form;
	};

	const swiss = fill(make(SWISS));
	assert.equal(swiss.swiss_form('shipping'), true);
	assert.equal(swiss.address_input('shipping').address_line1, 'Rue du Midi 10');
	assert.equal('house_number' in swiss.address_input('shipping'), false);

	const plain = fill(make(null));
	assert.equal(plain.swiss_form('shipping'), false);
	assert.equal(plain.address_input('shipping').address_line1, 'Rue du Midi');

	swiss.forms.shipping.country = 'France';
	assert.equal(swiss.address_input('shipping').address_line1, 'Rue du Midi');
});

test('the checkout recap prints the street with its number when the server joined them', () => {
	const { context } = load_page();
	const form = context.checkout({
		saved_addresses: [],
		saved_countries: {},
		country: 'Switzerland',
		is_guest: false,
		pickup_titles: {},
		market_switches: { countries: {}, markets: {} },
		phone_countries: [],
		default_address_format: {
			states: [],
			state_label: 'State',
			postcode_label: 'Postcode',
		},
	});
	form.state = {
		shipping_address: {
			address_line1: 'Rue du Midi',
			city: 'Lausanne',
			pincode: '1003',
			country: 'Switzerland',
			lines: ['Rue du Midi 10', '1003 Lausanne'],
		},
	};
	assert.equal(form.address_recap, 'Rue du Midi 10, 1003 Lausanne');
	form.state = { shipping_address: null };
	assert.equal(form.address_recap, '');
});
