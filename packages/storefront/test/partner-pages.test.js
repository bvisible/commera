// //// Neoffice — added file (no upstream equivalent): the buyer's API access page and the visitor's request of a pro account.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';
import * as business_account from '../business_account.js';
import * as partner_api from '../partner_api.js';
import { add_fake_fetch } from './fake-fetch.js';

const STARTER_SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);
const STOREFRONT = '/api/v2/method/commera.api.storefront';
const THEME = '/api/v2/method/neoffice_theme.b2b_requests';
const KEY = 'cmk_0123456789ab.SECRET-secret-secret-secret-1234';

// Runs the Starter script with a browser that refuses to remember anything, and returns what it registers.
function load_starter(sdk = {}) {
	const components = {};
	const listeners = {};
	const document_listeners = {};
	const touched = [];
	const refuse = (name) => () => {
		touched.push(name);
		throw new Error(`${name} must not be used`);
	};
	const storage = {
		getItem: refuse('storage.getItem'),
		setItem: refuse('storage.setItem'),
		removeItem: refuse('storage.removeItem'),
	};
	const page = { reloads: 0, copied: [] };
	const context = {
		commera: { t: (text) => text, ...sdk },
		localStorage: storage,
		sessionStorage: storage,
		history: { pushState: refuse('history.pushState'), replaceState: refuse('history.replaceState') },
		location: {
			reload() {
				page.reloads += 1;
			},
			set href(value) {
				touched.push(`location.href=${value}`);
			},
			set hash(value) {
				touched.push(`location.hash=${value}`);
			},
			set search(value) {
				touched.push(`location.search=${value}`);
			},
		},
		navigator: {
			clipboard: {
				async writeText(text) {
					page.copied.push(text);
				},
			},
		},
		addEventListener(name, listener) {
			(listeners[name] ??= []).push(listener);
		},
		document: {
			addEventListener(name, listener) {
				document_listeners[name] = listener;
			},
		},
		Alpine: {
			store() {},
			data(name, component) {
				components[name] = component;
			},
		},
	};
	context.window = context;
	vm.createContext(context);
	vm.runInContext(readFileSync(STARTER_SCRIPT, 'utf8'), context);
	document_listeners['alpine:init']();
	return { context, components, listeners, touched, page };
}

// The page's own listeners and the script's: every one registered for the event is called.
function fire(listeners, name, event = {}) {
	for (const listener of listeners[name] ?? []) listener(event);
}

function access_page(overrides = {}, drawn = 'Active') {
	const calls = [];
	const state = (extra = {}) => ({ enabled: true, access: { status: 'Active' }, ...extra });
	const sdk = {
		partner_api: {
			request_access: async (input) => {
				calls.push(['request_access', input]);
				return state({ access: { status: 'Requested' } });
			},
			create_key: async () => {
				calls.push(['create_key']);
				return state({ key: KEY });
			},
			delete_key: async () => {
				calls.push(['delete_key']);
				return state();
			},
			get_access: async () => state(),
			...overrides,
		},
	};
	const env = load_starter(sdk);
	const component = env.components.partner_api_access(drawn);
	component.$nextTick = (callback) => callback?.();
	component.$refs = { key: { select() {} } };
	component.init?.();
	return { ...env, component, calls };
}

// --- the SDK ---------------------------------------------------------------------------------------

test('the buyer reads and asks for an access through the partner API methods', async () => {
	const calls = add_fake_fetch({
		get_partner_access: { body: { data: { access: null } } },
	});
	assert.deepEqual(await partner_api.get_access(), { access: null });
	assert.equal(calls[0].options.method, 'GET');
	assert.ok(calls[0].url.startsWith(`${STOREFRONT}.partner_api.get_partner_access`));

	await partner_api.request_access({
		use_case: 'Sync my stock',
		expected_volume: '100 a day',
		wants_to_send_orders: true,
	});
	assert.equal(calls[1].url, `${STOREFRONT}.partner_api.request_partner_access`);
	assert.equal(calls[1].body.use_case, 'Sync my stock');
	assert.equal(calls[1].body.expected_volume, '100 a day');
	assert.equal(calls[1].body.wants_to_send_orders, 1);
});

test('a key is made and deleted with a POST, never a GET', async () => {
	const calls = add_fake_fetch({ create_partner_key: { body: { data: { key: KEY } } } });
	assert.equal((await partner_api.create_key()).key, KEY);
	await partner_api.delete_key();
	assert.deepEqual(
		calls.map((call) => [call.options.method, call.method]),
		[
			['POST', 'create_partner_key'],
			['POST', 'delete_partner_key'],
		],
	);
	assert.ok(calls.every((call) => !call.url.includes('?')));
});

test('a visitor files a request and looks up the register through the theme that keeps them', async () => {
	const calls = add_fake_fetch({
		submit_account_request: { body: { data: { status: 'success', reason: 'ok' } } },
		search_company: { body: { data: [{ name: 'Maison Exemple SA', uid: 'CHE-100.000.001' }] } },
	});
	const fields = { company_name: 'Maison Exemple SA', email: 'sam@example.test' };
	assert.deepEqual(await business_account.submit_request(fields), { status: 'success', reason: 'ok' });
	assert.equal(calls[0].url, `${THEME}.submit_account_request`);
	assert.equal(calls[0].body.company_name, 'Maison Exemple SA');

	assert.equal((await business_account.search_company('Maison')).length, 1);
	assert.ok(calls[1].url.startsWith(`${THEME}.search_company?term=Maison`));
	await business_account.company_details('CHE-100.000.001');
	assert.ok(calls[2].url.startsWith(`${THEME}.company_details?uid=CHE-100.000.001`));
	await business_account.lookup_pincode('1003');
	assert.ok(calls[3].url.startsWith(`${THEME}.lookup_pincode?pincode=1003`));
});

// --- the page of the API access ----------------------------------------------------------------------

test('a request needs words and then asks the shop and shows the page again', async () => {
	const { component, calls, page } = access_page();
	await component.request_access();
	assert.equal(calls.length, 0);
	assert.ok(component.error);

	component.use_case = '  Sync my stock ';
	component.expected_volume = '100 a day';
	component.wants_to_send_orders = true;
	await component.request_access();
	// Objects made inside the script's realm are compared as the page would send them.
	assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), [
		'request_access',
		{ use_case: 'Sync my stock', expected_volume: '100 a day', wants_to_send_orders: true },
	]);
	assert.equal(page.reloads, 1);
});

test('the key lives in the page and nowhere else', async () => {
	const { component, touched, page } = access_page();
	await component.create_key();
	assert.equal(component.key, KEY);
	assert.equal(component.key_open, true);
	assert.deepEqual(touched, []); // no storage, no history, no address
	assert.equal(page.reloads, 0); // a reload would lose it before it was copied
	assert.equal(JSON.stringify(Object.keys(component).filter((name) => name !== 'key' && String(component[name]).includes('SECRET'))), '[]');
});

test('a page the shop has overtaken is drawn again instead of a puzzling refusal', async () => {
	const refuse = async () => {
		throw new Error('There is no active access to make a key for.');
	};
	const now = (status) => async () => ({ enabled: true, access: status && { status } });

	// suspended while the page was open: the page says so itself
	const suspended = access_page({ create_key: refuse, get_access: now('Suspended') });
	await suspended.component.create_key();
	assert.equal(suspended.page.reloads, 1);
	assert.equal(suspended.component.error, '');
	assert.equal(suspended.component.key_open, false);

	// asked already in another tab
	const asked = access_page({ request_access: refuse, get_access: now('Requested') }, '');
	asked.component.use_case = 'Sync my stock';
	await asked.component.request_access();
	assert.equal(asked.page.reloads, 1);

	// a refusal of another kind is read where it happened
	const same = access_page({ create_key: refuse });
	await same.component.create_key();
	assert.equal(same.page.reloads, 0);
	assert.match(same.component.error, /no active access/);

	// the shop closed the API: its state is refused too, and the first refusal stays readable
	const closed = access_page({ create_key: refuse, get_access: refuse });
	await closed.component.create_key();
	assert.equal(closed.page.reloads, 0);
	assert.match(closed.component.error, /no active access/);
});

test('the window of the key closes only once the buyer says it is stored', async () => {
	const { component, page } = access_page();
	await component.create_key();
	component.done();
	assert.equal(component.key, KEY); // not ticked: still open
	assert.equal(component.key_open, true);

	component.stored = true;
	component.done();
	assert.equal(component.key, '');
	assert.equal(component.key_open, false);
	assert.equal(page.reloads, 1); // the page is drawn again from the server: the key is gone for good
});

test('the key goes when the page is left and the page is drawn again if a browser brings it back', async () => {
	const { component, listeners, page } = access_page();
	await component.create_key();
	fire(listeners, 'pagehide');
	assert.equal(component.key, '');
	assert.equal(component.key_open, false);

	fire(listeners, 'pageshow', { persisted: false });
	assert.equal(page.reloads, 0);
	fire(listeners, 'pageshow', { persisted: true });
	assert.equal(page.reloads, 1);
});

test('copying puts the key on the clipboard and says so', async () => {
	const { component, page } = access_page();
	await component.create_key();
	await component.copy_key();
	assert.deepEqual(page.copied, [KEY]);
	assert.equal(component.copied, true);
});

test('a browser without a clipboard leaves the key selected to copy by hand', async () => {
	const { component, context } = access_page();
	context.navigator.clipboard = undefined;
	let selected = 0;
	component.$refs.key.select = () => {
		selected += 1;
	};
	await component.create_key();
	await component.copy_key();
	assert.equal(selected, 1);
	assert.equal(component.copied, false);
});

test('replacing and deleting the key ask first, because the old key stops at once', async () => {
	const { component, calls, page } = access_page();
	component.ask_to('delete');
	assert.equal(component.confirming, 'delete');
	component.cancel();
	assert.equal(component.confirming, '');
	assert.equal(calls.length, 0);

	component.ask_to('delete');
	await component.delete_key();
	assert.deepEqual(calls, [['delete_key']]);
	assert.equal(page.reloads, 1);

	await component.replace_key(); // not asked first: nothing happens
	assert.equal(calls.length, 1);
	component.ask_to('replace');
	await component.replace_key();
	assert.deepEqual(calls[1], ['create_key']);
	assert.equal(component.key, KEY);
	assert.equal(component.confirming, '');
});

test('a refusal of the shop is shown and the key is not kept', async () => {
	const { component } = access_page({
		create_key: async () => {
			throw new Error('Too many keys made this hour. Try again later.');
		},
	});
	await component.create_key();
	assert.equal(component.key, '');
	assert.equal(component.error, 'Too many keys made this hour. Try again later.');
});

// --- the request of a pro account ---------------------------------------------------------------------

function request_form(overrides = {}) {
	const calls = [];
	const sdk = {
		business_account: {
			submit_request: async (fields) => {
				calls.push(['submit_request', fields]);
				return { status: 'success', reason: 'ok' };
			},
			search_company: async (term) => {
				calls.push(['search_company', term]);
				return [{ name: 'Maison Exemple SA', uid: 'CHE-100.000.001', city: 'Lausanne' }];
			},
			company_details: async (uid) => {
				calls.push(['company_details', uid]);
				return { street: 'Rue du Lac', house_number: '4', pincode: '1003', city: 'Lausanne' };
			},
			lookup_pincode: async (pincode) => {
				calls.push(['lookup_pincode', pincode]);
				return [{ city: 'Lausanne' }];
			},
			...overrides,
		},
	};
	const env = load_starter(sdk);
	const component = env.components.pro_account_request();
	component.$nextTick = (callback) => callback?.();
	return { ...env, component, calls };
}

const COMPLETE = {
	company_name: 'Maison Exemple SA',
	first_name: 'Sam',
	last_name: 'Example',
	email: 'sam@cafe-example.test',
	address_line1: 'Rue du Lac',
	house_number: '4',
	pincode: '1003',
	city: 'Lausanne',
	country: 'Switzerland',
};

test('the form starts in Switzerland and asks for the same things as the form of the theme', () => {
	const { component } = request_form();
	for (const name of [
		'company_name',
		'tax_id',
		'website',
		'first_name',
		'last_name',
		'email',
		'phone',
		'address_line1',
		'house_number',
		'pincode',
		'city',
		'country',
		'message',
	]) {
		assert.ok(name in component.form, name);
	}
	assert.equal(component.form.country, 'Switzerland');
});

test('what is missing is said before anything is sent', async () => {
	const { component, calls } = request_form();
	Object.assign(component.form, COMPLETE, { house_number: '' });
	await component.send();
	assert.equal(calls.length, 0);
	assert.ok(component.error);
	assert.equal(component.sent, false);
});

test('a complete request is sent once and the buyer reads where the answer will come', async () => {
	const { component, calls, context } = request_form();
	const scrolled = [];
	context.scrollTo = (...to) => scrolled.push(to);
	Object.assign(component.form, COMPLETE, { email: '  Sam@Cafe-Example.test ' });
	await component.send();
	assert.equal(calls.length, 1);
	assert.equal(calls[0][1].email, 'sam@cafe-example.test');
	assert.equal(calls[0][1].company_name, 'Maison Exemple SA');
	assert.equal(component.sent, true);
	assert.equal(component.sent_to, 'sam@cafe-example.test');
	assert.deepEqual(scrolled, [[0, 0]]); // the button was at the foot of a long form: the thanks are read from their top
	await component.send(); // a second click does not send twice
	assert.equal(calls.length, 1);
});

test('the answer is the same for an address that is known and one that is not', async () => {
	const answers = [];
	for (const email of ['known@example.test', 'new@example.test']) {
		const { component } = request_form();
		Object.assign(component.form, COMPLETE, { email });
		await component.send();
		answers.push([component.sent, component.error]);
	}
	assert.deepEqual(answers[0], answers[1]);
});

test('a refusal of the form is shown and the request can be sent again', async () => {
	const { component } = request_form({
		submit_request: async () => ({ status: 'error', reason: 'Please enter a valid email address.' }),
	});
	Object.assign(component.form, COMPLETE);
	await component.send();
	assert.equal(component.sent, false);
	assert.equal(component.error, 'Please enter a valid email address.');
	assert.equal(component.busy, false);
});

test('the commercial register fills the company and its address', async () => {
	const { component, calls } = request_form();
	component.form.company_name = 'Maison';
	await component.search();
	assert.equal(component.suggestions.length, 1);
	await component.pick(component.suggestions[0]);
	assert.equal(component.form.company_name, 'Maison Exemple SA');
	assert.equal(component.form.tax_id, 'CHE-100.000.001');
	assert.equal(component.form.address_line1, 'Rue du Lac');
	assert.equal(component.form.house_number, '4');
	assert.equal(component.form.pincode, '1003');
	assert.equal(component.form.city, 'Lausanne');
	assert.equal(component.suggestions.length, 0);
	assert.deepEqual(
		calls.map((call) => call[0]),
		['search_company', 'company_details'],
	);
});

test('the arrows walk the companies found and Enter picks one instead of sending the form', async () => {
	const { component, calls } = request_form({
		search_company: async () => [{ name: 'One SA', uid: 'CHE-1' }, { name: 'Two SA', uid: 'CHE-2' }],
	});
	const seen = [];
	component.$refs = {
		companies: { querySelectorAll: () => [0, 1].map((row) => ({ scrollIntoView: () => seen.push(row) })) },
	};
	const enter = () => {
		const event = { prevented: false, preventDefault: () => (event.prevented = true) };
		return event;
	};
	component.move_active(1); // nothing found yet
	assert.equal(component.active, -1);

	component.form.company_name = 'SA!';
	await component.search();
	const sending = enter();
	await component.pick_active(sending);
	assert.equal(sending.prevented, false); // nothing walked to: Enter sends the form as everywhere

	component.move_active(1);
	component.move_active(1);
	assert.equal(component.active, 1);
	component.move_active(1);
	assert.equal(component.active, 0); // round again
	component.move_active(-1);
	assert.deepEqual(seen, [0, 1, 0, 1]);

	const picking = enter();
	await component.pick_active(picking);
	assert.equal(picking.prevented, true);
	assert.equal(component.form.company_name, 'Two SA');
	assert.equal(component.active, -1);
	assert.deepEqual(calls.at(-1), ['company_details', 'CHE-2']);
});

test('the register is not asked for less than three letters', async () => {
	const { component, calls } = request_form();
	component.form.company_name = 'Ma';
	await component.search();
	assert.equal(calls.length, 0);
	assert.equal(component.suggestions.length, 0);
});

test('a postcode that names one town fills the town, and never overwrites one typed', async () => {
	const { component, calls } = request_form();
	component.form.pincode = '1003';
	await component.fill_town();
	assert.equal(component.form.city, 'Lausanne');
	component.form.city = 'Renens';
	await component.fill_town();
	assert.equal(component.form.city, 'Renens');
	assert.equal(calls.length, 1);
});
