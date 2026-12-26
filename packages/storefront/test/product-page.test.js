//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

// The page of a product shares the stock and the e-mail of a size with the cards.
const SCRIPTS = ['product_cards.js', 'product_page.js'].map(
	(name) =>
		new URL(
			`../../../commera/public/themes/commera_standard/scripts/${name}`,
			import.meta.url,
		),
);

const PAGE = {
	sizes: {
		'CAR-05': {
			references: { code: 'CAR-05' },
			stock: { text: 'Sold out', short: 'Sold out', tone: 'gray' },
		},
		'CAR-1': {
			references: { code: 'CAR-1', barcode: '7612345678900' },
			stock: {
				text: 'In stock: 12 pieces',
				short: 'In stock: 12',
				tone: 'green',
			},
		},
	},
	sources: {
		'CAR-1|Supplier': { text: 'On order', short: 'On order', tone: 'amber' },
	},
	photos: [
		{ full: '/large-0.webp', fallback: '/small-0.webp' },
		{ full: '/large-1.webp', fallback: '/small-1.webp' },
	],
};
const COUNT = 3; // two photos and a film

class Picture {}

function load_script({ dir = 'ltr', phone = false, ...globals } = {}) {
	const context = {
		Intl,
		URL,
		location: { href: 'https://shop.example.test/en/products/carafe' },
		Image: Picture,
		document: {
			documentElement: { dir, lang: 'en' },
			body: {},
			addEventListener() {},
		},
		matchMedia: () => ({ matches: phone }),
		...globals,
	};
	vm.createContext(context);
	for (const script of SCRIPTS)
		vm.runInContext(readFileSync(script, 'utf8'), context);
	return context;
}

function open_page(options) {
	const context = load_script(options);
	const form = {
		image: 0,
		source: null,
		chosen: 'CAR-1',
		init() {
			this.started = true;
		},
		get variant() {
			const known = this.variants?.find(({ id }) => id === this.chosen);
			return this.chosen && (known ?? { id: this.chosen });
		},
		move_image(step, count) {
			this.image = (this.image + step + count) % count;
		},
		scroll_rail_to_image() {},
	};
	Object.assign(form, options?.form);
	const page = context.product_page(form, { ...PAGE, ...options?.page });
	const watchers = {};
	Object.assign(page, {
		$watch(name, watcher) {
			watchers[name] = watcher;
		},
		$nextTick: (run) => run(),
		$root: { querySelector: () => null },
		$refs: {
			add_button: {},
			zoom_photo: {
				clientWidth: 400,
				clientHeight: 600,
				naturalWidth: 1600,
				naturalHeight: 1600,
			},
			stage: {
				getBoundingClientRect: () => ({
					left: 0,
					top: 0,
					width: 400,
					height: 600,
				}),
			},
		},
	});
	page.init();
	// Alpine tells the watchers when the picture changes; nothing does here.
	const move_image = page.move_image;
	page.move_image = function (step, count) {
		move_image.call(this, step, count);
		watchers.image();
	};
	return page;
}

function touch(pointerId, clientX, clientY, pointerType = 'touch') {
	return {
		pointerId,
		pointerType,
		clientX,
		clientY,
		button: 0,
		type: 'pointer',
		currentTarget: { setPointerCapture() {} },
	};
}

function press_key(page, key) {
	page.steer_zoom(
		{
			key,
			target: { closest: () => null },
			preventDefault() {},
			stopPropagation() {},
		},
		COUNT,
	);
}

test('the page says the references and the stock of the chosen size', () => {
	const page = open_page();
	assert.equal(page.started, true);
	assert.equal(page.get_reference('barcode'), '7612345678900');
	assert.equal(page.stock.text, 'In stock: 12 pieces');
	page.chosen = 'CAR-05';
	assert.equal(page.get_reference('barcode'), '');
	assert.equal(page.stock.tone, 'gray');
	page.chosen = null;
	assert.equal(page.stock, null);
});

test('the stock line is the one of the stock the shopper picked', () => {
	const page = open_page();
	page.source = { warehouse: 'Supplier' };
	assert.equal(page.stock.text, 'On order');
	page.source = { warehouse: 'A stock without a line' };
	assert.equal(page.stock.text, 'In stock: 12 pieces');
});

test('the large photo is asked for in the full screen view only', () => {
	const page = open_page();
	assert.equal(page.zoom_source, '');
	page.open_zoom(1);
	assert.equal(page.image, 1);
	assert.equal(page.zoom_source, '/small-1.webp');
	page.loaded_photo = '/large-1.webp';
	assert.equal(page.zoom_source, '/large-1.webp');
	page.close_zoom();
	assert.equal(page.zoom_source, '');
});

test('the buttons enlarge up to four times and never under the whole picture', () => {
	const page = open_page();
	page.open_zoom();
	const scales = [];
	for (let index = 0; index < 6; index++) {
		page.step_zoom(1);
		scales.push(page.zoom.scale);
	}
	assert.deepEqual(scales, [1.5, 2, 3, 4, 4, 4]);
	assert.equal(page.zoom_label, '400%');
	for (let index = 0; index < 6; index++) page.step_zoom(-1);
	assert.equal(page.zoom.scale, 1);
});

test('a press enlarges around the finger, the next one shows the whole picture', () => {
	const page = open_page();
	page.open_zoom();
	page.grab_photo(touch(1, 300, 300));
	page.drop_photo(touch(1, 300, 300), COUNT);
	assert.equal(page.zoom.scale, 2);
	// 100 px right of the middle stays under the finger: the picture moved 100 px left.
	assert.equal(page.zoom.x, -100);
	page.grab_photo(touch(1, 200, 300));
	page.drop_photo(touch(1, 200, 300), COUNT);
	assert.deepEqual({ ...page.zoom }, { scale: 1, x: 0, y: 0 });
});

test('two fingers enlarge, and the hint leaves', () => {
	const page = open_page();
	page.open_zoom();
	page.grab_photo(touch(1, 150, 300));
	page.grab_photo(touch(2, 250, 300));
	page.drag_photo(touch(1, 50, 300));
	page.drag_photo(touch(2, 350, 300));
	assert.equal(page.zoom.scale, 3);
	assert.equal(page.pinched, true);
	page.drag_photo(touch(2, 1350, 300));
	assert.equal(page.zoom.scale, 4);
	page.drag_photo(touch(2, 60, 300));
	assert.equal(page.zoom.scale, 1);
	page.drag_photo(touch(2, 350, 300));
	page.drop_photo(touch(2, 350, 300), COUNT);
	page.drop_photo(touch(1, 50, 300), COUNT);
	assert.equal(page.zoom.scale, 3);
	assert.equal(page.image, 0);
});

test('an enlarged picture stops at its own edge', () => {
	const page = open_page();
	page.open_zoom();
	page.toggle_zoom({ x: 0, y: 0 });
	page.grab_photo(touch(1, 200, 300));
	page.drag_photo(touch(1, 2000, 2000));
	// Drawn 400 by 400 in a box of 400 by 600, twice as large: 200 px each way, 100 px up and down.
	assert.deepEqual({ ...page.zoom }, { scale: 2, x: 200, y: 100 });
});

test('a double press enlarges once, as a single one does', () => {
	const page = open_page();
	page.open_zoom();
	const press = (timeStamp) => {
		const event = { ...touch(1, 200, 300, 'mouse'), timeStamp };
		page.grab_photo(event);
		page.drop_photo(event, COUNT);
	};
	press(1000);
	press(1180);
	assert.equal(page.zoom.scale, 2);
	press(3000);
	press(3180);
	assert.equal(page.zoom.scale, 1);
});

test('a swipe goes to the next photo, a short one comes back', () => {
	const page = open_page();
	page.open_zoom();
	const swipe = (from, to) => {
		page.grab_photo(touch(1, from, 300));
		page.drag_photo(touch(1, to, 300));
		page.drop_photo(touch(1, to, 300), COUNT);
	};
	swipe(300, 270);
	assert.equal(page.image, 0);
	assert.equal(page.zoom.x, 0);
	swipe(300, 100);
	assert.equal(page.image, 1);
	swipe(100, 300);
	assert.equal(page.image, 0);
});

test('a swipe goes the other way where the page reads right to left', () => {
	const page = open_page({ dir: 'rtl' });
	page.open_zoom();
	page.grab_photo(touch(1, 100, 300));
	page.drag_photo(touch(1, 300, 300));
	page.drop_photo(touch(1, 300, 300), COUNT);
	assert.equal(page.image, 1);
});

test('the keyboard moves an enlarged picture, then goes to the next one', () => {
	const page = open_page();
	page.open_zoom();
	press_key(page, 'ArrowRight');
	assert.equal(page.image, 1);
	press_key(page, '+');
	assert.equal(page.zoom.scale, 1.5);
	press_key(page, 'ArrowRight');
	press_key(page, 'ArrowRight');
	assert.deepEqual([page.image, page.zoom.x], [1, -100]);
	press_key(page, 'ArrowRight');
	assert.deepEqual([page.image, page.zoom.scale], [2, 1]);
	press_key(page, 'Escape');
	assert.equal(page.zoomed, false);
});

test('another picture stops the film', () => {
	const page = open_page();
	page.move_image(2, COUNT);
	page.playing = 'page-2';
	page.move_image(1, COUNT);
	assert.equal(page.playing, '');
	assert.equal(page.image, 0);
});

test('several panels stay open, and a phone opens fewer', () => {
	const settings = {
		opened: ['description', 'specifications'],
		opened_on_phone: ['specifications'],
	};
	const open_panels = (options) => {
		const panels = load_script(options).product_panels('main', settings);
		panels.init();
		return panels;
	};
	const panels = open_panels();
	panels.toggle('block-1');
	assert.deepEqual(
		[...panels.opened],
		['description', 'specifications', 'block-1'],
	);
	panels.toggle('description');
	assert.equal(panels.is_open('description'), false);
	assert.deepEqual(
		[...open_panels({ phone: true }).opened],
		['specifications'],
	);
});

test('the theme editor opens the block a merchant picks', () => {
	const panels = load_script().product_panels('main', {
		opened: [],
		opened_on_phone: [],
	});
	const block = { dataset: { commeraBlock: 'care', accordionKey: 'block-1' } };
	panels.$root = { querySelectorAll: () => [block] };
	panels.init();
	panels.select({ detail: { section: 'other', id: 'care' } });
	assert.equal(panels.is_open('block-1'), false);
	panels.select({ detail: { section: 'main', id: 'care' } });
	assert.equal(panels.is_open('block-1'), true);
});

test('a defect is shown in the gallery, and in full screen on a phone', () => {
	const page = open_page();
	page.show_photo(1);
	assert.deepEqual([page.image, page.zoomed], [1, false]);
	const phone = open_page({ phone: true });
	phone.show_photo(1);
	assert.deepEqual([phone.image, phone.zoomed], [1, true]);
});

test('the bar of a phone says the stock, else the guarantee of the unit', () => {
	const page = open_page({
		page: { sizes: { used: { stock: null, note: '12-month guarantee' } } },
	});
	assert.equal(page.bar_note, '');
	page.chosen = 'used';
	assert.equal(page.bar_note, '12-month guarantee');
	assert.equal(open_page().bar_note, 'In stock: 12');
});

const WAITED = {
	sizes: {
		'CAR-05': { notify: true, stock: { text: 'Sold out', tone: 'gray' } },
		'CAR-1': { to_order: true, stock: { text: 'On order', tone: 'amber' } },
	},
};

function open_sold_out({
	is_guest = false,
	href,
	sizes,
	refuse,
	variants,
	quotes,
	asks_prices,
} = {}) {
	const asked = [];
	const replaced = [];
	const sent = [];
	const address = href ?? 'https://shop.example.test/en/products/carafe?a=1';
	const options = {
		location: { href: address },
		history: {
			state: null,
			replaceState: (state, title, url) => replaced.push(String(url)),
		},
		commera: {
			product: {
				has_options: (variant, wanted) => variant.size === wanted.size,
			},
			products: {
				async notify_when_in_stock(item_code) {
					if (refuse) throw new Error(refuse);
					asked.push(item_code);
				},
			},
		},
		page: sizes ? { sizes, quotes, asks_prices } : WAITED,
		form: {
			is_guest,
			chosen: 'CAR-05',
			busy: false,
			error: '',
			variants: variants ?? [
				{ id: 'CAR-05', size: 'half' },
				{ id: 'CAR-1', size: 'one' },
				{ id: 'CAR-2', size: 'two' },
			],
			get_options_through: (option, value) => ({
				size: variants?.[value].size ?? ['half', 'one', 'two'][value],
			}),
			is_available: (option, value) => value === 1,
			$dispatch: (name, detail) => sent.push([name, detail.redirect]),
			async save(change, action) {
				this.busy = action;
				try {
					await change();
				} catch (error) {
					this.error = error.message;
				}
				this.busy = false;
			},
		},
	};
	return { page: open_page(options), asked, replaced, sent };
}

test('a shopper asks once to be told when a size is back', async () => {
	const { page, asked } = open_sold_out();
	assert.equal(page.closed, true);
	assert.equal(page.is_awaited, false);
	await page.notify_me();
	await page.notify_me();
	assert.deepEqual(asked, ['CAR-05']);
	assert.equal(page.is_awaited, true);
	page.chosen = 'CAR-1';
	assert.equal(page.is_awaited, false);
	assert.equal(page.closed, false);
});

test('a refused request says why and can be sent again', async () => {
	const { page } = open_sold_out({ refuse: 'Not found' });
	await page.notify_me();
	assert.equal(page.error, 'Not found');
	assert.equal(page.is_awaited, false);
});

test('a size asked for on another day says so', () => {
	const sizes = { 'CAR-05': { notify: true, awaited: true } };
	assert.equal(open_sold_out({ sizes }).page.is_awaited, true);
});

test('a visitor signs in, then the page finishes the request', async () => {
	const visitor = open_sold_out({ is_guest: true });
	await visitor.page.notify_me();
	assert.deepEqual(visitor.asked, []);
	const back = '/en/products/carafe?a=1&variant=CAR-05&notify_me=1';
	assert.deepEqual(visitor.sent, [['open-auth', back]]);

	const href = `https://shop.example.test${back}`;
	const shopper = open_sold_out({ href });
	assert.deepEqual(shopper.asked, ['CAR-05']);
	assert.deepEqual(shopper.replaced, [
		'https://shop.example.test/en/products/carafe?a=1&variant=CAR-05',
	]);
	// Someone who closed the window of the sign-in is not asked again.
	assert.deepEqual(open_sold_out({ href, is_guest: true }).sent, []);
});

test('a size back in stock since the sign-in is not asked for', () => {
	const href = 'https://shop.example.test/en/products/carafe?notify_me=1';
	const sizes = { 'CAR-05': { notify: false } };
	assert.deepEqual(open_sold_out({ href, sizes }).asked, []);
});

test('a sold-out size can be chosen only where the shop offers to write', () => {
	const { page } = open_sold_out();
	assert.deepEqual(
		[0, 1, 2].map((value) => page.is_offered(0, value)),
		[true, true, false],
	);
});

// //// Neoffice — a quote is asked for a size that cannot be put in a cart
test('a size on request, or sold out, is chosen where the shop answers with a quote', () => {
	const sizes = { 'CAR-05': {}, 'CAR-3': { sold: true } };
	const variants = [
		{ id: 'CAR-05', size: '0.5', available: false, price: 20 },
		{ id: 'CAR-1', size: '1', available: true, price: 30 },
		{ id: 'CAR-2', size: '2', available: false, price: null },
		{ id: 'CAR-3', size: '3', available: false, price: 40 },
		{ id: 'CAR-4', size: '4', price: null, price_on_request: true },
	];
	const read = (quotes) => {
		const { page } = open_sold_out({ sizes, variants, quotes });
		return variants.map((_, value) => [
			page.is_offered(0, value),
			page.is_struck(0, value),
		]);
	};
	const closed = [false, false];
	const plain = [true, false];
	assert.deepEqual(read(false), [closed, plain, closed, closed, closed]);
	assert.deepEqual(read(true), [[true, true], plain, closed, closed, plain]);
});

// //// Neoffice — a size on request among priced ones, on a page that leads to its price
test('a size on request is chosen on its page, and asks for its price there', () => {
	const sizes = { 'CAR-05': {} };
	const variants = [
		{ id: 'CAR-05', size: '0.5', available: false, price: 20 },
		{ id: 'CAR-1', size: '1', available: true, price: 30 },
		{ id: 'CAR-4', size: '4', price: null, price_on_request: true },
	];
	for (const quotes of [false, true]) {
		const { page } = open_sold_out({
			sizes,
			variants,
			quotes,
			asks_prices: true,
		});
		assert.deepEqual([page.is_offered(0, 2), page.is_struck(0, 2)], [true, false]);
		assert.equal(page.is_offered(0, 0), quotes);
		page.chosen = 'CAR-4';
		assert.equal(page.asks_price, true);
		// Its button is the page's own, not the line under a sold-out size.
		assert.equal(page.can_ask_sold_out, false);
		page.chosen = 'CAR-1';
		assert.equal(page.asks_price, false);
		page.chosen = 'CAR-05';
		assert.equal(page.can_ask_sold_out, quotes);
	}
});

// //// Neoffice — a used unit that found its buyer, whose price was on request
test('a used unit already sold is not asked for', () => {
	const variants = [{ id: 'CAR-4', size: '4', price: null, price_on_request: true }];
	const sizes = { 'CAR-4': { sold: true } };
	const { page } = open_sold_out({ sizes, variants, quotes: true, asks_prices: true });
	page.chosen = 'CAR-4';
	assert.equal(page.asks_price, false);
	assert.equal(page.is_offered(0, 0), false);
});

test('what comes from a supplier is ordered, whichever way it is told', () => {
	const { page } = open_sold_out();
	assert.equal(page.to_order, false);
	page.chosen = 'CAR-1';
	assert.equal(page.to_order, true);
	page.source = { warehouse: 'Store', from_supplier: false };
	assert.equal(page.to_order, false);
	page.source = { warehouse: 'Supplier', from_supplier: true };
	assert.equal(page.to_order, true);
});
