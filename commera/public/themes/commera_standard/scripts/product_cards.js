//// Neoffice — added file (no upstream equivalent)
// The cards of the products. What this device remembers, seen or searched, leaves it only to draw its own cards.

const ADDED_FOR = 2000;
const VIEW_KEY = 'commera_view';
const SEEN_KEY = 'commera_seen_products';
const SEARCHES_KEY = 'commera_searches';
const SEEN_LIMIT = 12;
const SEEN_IN_SEARCH = 4;
const SEARCHES_LIMIT = 3;
const LONGEST_SEARCH = 60;

// Copies getters as getters: spreading `form` would freeze them at their first value.
function extend_component(form, additions) {
	return Object.defineProperties(
		form,
		Object.getOwnPropertyDescriptors(additions),
	);
}

function is_visitor() {
	return document.documentElement.dataset.visitor !== undefined;
}

// Leads a visitor to sign in, then back to this page, which finishes what he asked (finish_asked_change).
function sign_in_for(name, value) {
	const url = new URL(location.href);
	url.searchParams.set(name, value);
	globalThis.dispatchEvent(
		new CustomEvent('open-auth', {
			detail: { redirect: url.pathname + url.search },
		}),
	);
}

const ASKED_CHANGES = {
	save_product: { change: (id) => commera.wishlist.add(id), mark: 'saved' },
	notify_item: {
		change: (code) => commera.products.notify_when_in_stock(code),
		mark: 'awaited',
	},
};

async function finish_asked_change() {
	const url = new URL(location.href);
	for (const [name, { change, mark }] of Object.entries(ASKED_CHANGES)) {
		const value = url.searchParams.get(name);
		if (!value) continue;
		url.searchParams.delete(name);
		history.replaceState(history.state, '', url);
		if (is_visitor()) continue;
		try {
			await change(value);
		} catch {
			continue; // the mark stays off: one more click asks again
		}
		globalThis.dispatchEvent(
			new CustomEvent('card-changed', { detail: { mark, value } }),
		);
	}
}

function product_card() {
	return {
		busy: false,
		error: '',
		qty: 1,
		added: false,
		saved: false,
		awaited: false,
		limited: false,

		// The counter of the list view: past the most units of a line, the cart would refuse the addition.
		get at_line_limit() {
			return this.limited && this.qty >= get_line_limit();
		},

		add_one() {
			this.limited = this.qty >= get_line_limit();
			if (!this.limited) this.qty++;
		},

		init() {
			const { product, item, saved, awaited } = this.$root.dataset;
			this.saved = saved !== undefined;
			this.awaited = awaited !== undefined;
			// The same product may be on the page twice, in a list and among those seen.
			this.on_change = ({ detail }) => {
				if (detail.value === (detail.mark === 'saved' ? product : item))
					this[detail.mark] = detail.on ?? true;
			};
			globalThis.addEventListener('card-changed', this.on_change);
		},

		destroy() {
			globalThis.removeEventListener('card-changed', this.on_change);
		},

		show_added() {
			this.added = true;
			setTimeout(() => {
				this.added = false;
			}, ADDED_FOR);
		},

		async add() {
			if (this.busy) return;
			const { item, price, currency } = this.$root.dataset;
			await save_change(
				this,
				async () => {
					const { qty } = this;
					await commera.cart.add_lines([{ item_code: item, qty }]);
					track_add_to_cart({ item_code: item, price, qty, currency });
					this.qty = 1;
					this.show_added();
					globalThis.dispatchEvent(new CustomEvent('added-to-cart'));
				},
				'add',
			);
		},

		// The window opens once it has something to show: the button waits in the meantime.
		async choose() {
			if (this.busy) return;
			await save_change(
				this,
				async () => {
					const choice = await commera.products.get_choice(
						this.$root.dataset.handle,
					);
					globalThis.dispatchEvent(
						new CustomEvent('choose-size', {
							detail: { choice, on_added: () => this.show_added() },
						}),
					);
				},
				'choose',
			);
		},

		async notify() {
			if (this.busy || this.awaited) return;
			const { item } = this.$root.dataset;
			if (is_visitor()) {
				sign_in_for('notify_item', item);
				return;
			}
			await save_change(
				this,
				async () => {
					await commera.products.notify_when_in_stock(item);
					this.awaited = true;
				},
				'notify',
			);
		},

		async toggle_saved() {
			if (this.busy) return;
			const { product } = this.$root.dataset;
			if (is_visitor()) {
				sign_in_for('save_product', product);
				return;
			}
			await save_change(
				this,
				async () => {
					await (this.saved
						? commera.wishlist.remove(product)
						: commera.wishlist.add(product));
					const detail = { mark: 'saved', value: product, on: !this.saved };
					globalThis.dispatchEvent(new CustomEvent('card-changed', { detail }));
				},
				'save',
			);
		},
	};
}

// The most units of an item a line of the cart takes, whatever the stock (`data-line-limit`, components/base.html). A
// page that does not say it leaves the cart to decide.
function get_line_limit() {
	return (
		Number(document.documentElement?.dataset?.lineLimit) ||
		Number.POSITIVE_INFINITY
	);
}

// What makes a line of its own beside the item and its stock: the amount of a gift card, or the option of a choice.
function get_line_attributes(form) {
	if (form.gift_card) return { gift_card_amount: form.gift_amount ?? 0 };
	const { line_choice } = form;
	return line_choice ? { [line_choice.key]: form.chosen_choice } : {};
}

// How many the line this form would add to still takes. The cart keeps each attribute as a text.
function get_line_room(form) {
	const wanted = Object.entries(get_line_attributes(form));
	const in_line = (Alpine.store('cart').cart?.lines ?? [])
		.filter(({ item_code, warehouse, attributes }) => {
			const said = attributes ?? {};
			return (
				item_code === form.variant?.id &&
				(!form.source || warehouse === form.source.warehouse) &&
				Object.keys(said).length === wanted.length &&
				wanted.every(([key, value]) => said[key] === String(value))
			);
		})
		.reduce((sum, line) => sum + line.qty, 0);
	return Math.max(get_line_limit() - in_line, 0);
}

// Upstream's form counts up to the stock alone: past the most units of a line, the cart refused the addition. A stock
// that is smaller still answers for itself.
function limit_line(form) {
	const { add_one, add_to_cart } = form; // extend_component writes over them
	return extend_component(form, {
		line_limited: null,

		// The most of this line, when that is what stops the counter.
		get line_room() {
			const room = get_line_room(this);
			return room < (this.quantity_left ?? Number.POSITIVE_INFINITY)
				? room
				: null;
		},

		get at_line_limit() {
			const { line_room } = this;
			return (
				this.line_limited === (this.variant?.id ?? '') &&
				line_room !== null &&
				this.qty >= line_room
			);
		},

		add_one() {
			const { line_room } = this;
			if (line_room === null || this.qty < line_room) return add_one.call(this);
			this.line_limited = this.variant?.id ?? '';
		},

		async add_to_cart() {
			const { line_room } = this;
			if (
				!this.busy &&
				this.variant &&
				line_room !== null &&
				this.qty > line_room
			) {
				this.line_limited = this.variant.id;
				this.qty = Math.max(line_room, 1);
				if (!line_room) return;
			}
			await add_to_cart.call(this);
		},
	});
}

// The stock of the chosen size and the e-mail of its return, for the product page and the window of a card; `page` is
// describe_product_page(). Each gives sign_in_to_be_notified(item_code), where a visitor comes back to.
function sized_form(form, page) {
	return extend_component(limit_line(form), {
		awaited: [],

		get size() {
			return page.sizes[this.variant?.id] ?? null;
		},

		get stock() {
			const from = this.source && `${this.variant.id}|${this.source.warehouse}`;
			return page.sources[from] ?? this.size?.stock ?? null;
		},

		// The chosen stock comes from a supplier, or the size sells beyond an empty shelf: it is ordered.
		get to_order() {
			return this.source ? this.source.from_supplier : !!this.size?.to_order;
		},

		// The cart button gives way: the unit is sold, or the shop offers to write when the size is back.
		get closed() {
			return !!(this.size?.sold || this.size?.notify);
		},

		// Another size or stock of this value can still be asked for, though none can be bought.
		is_offered(option_index, value_index) {
			const wanted = this.get_options_through(option_index, value_index);
			return (
				this.is_available(option_index, value_index) ||
				form.variants.some(
					(variant) =>
						(page.sizes[variant.id]?.notify || this.takes_a_quote(variant)) &&
						commera.product.has_options(variant, wanted),
				)
			);
		},

		// A size that no cart takes: on request, where the page leads to its price (`asks_prices`, the product page), or sold
		// out for now in a shop that answers with a quote (`quotes`).
		takes_a_quote(variant) {
			if (variant.available || page.sizes[variant.id]?.sold) return false;
			if (variant.price_on_request) return !!(page.asks_prices || page.quotes);
			return !!page.quotes && typeof variant.price === 'number';
		},

		// Struck through: sold out. A size on request is not, whatever its stock.
		is_struck(option_index, value_index) {
			const wanted = this.get_options_through(option_index, value_index);
			return (
				this.is_offered(option_index, value_index) &&
				!this.is_available(option_index, value_index) &&
				!form.variants.some(
					(variant) =>
						variant.price_on_request &&
						this.takes_a_quote(variant) &&
						commera.product.has_options(variant, wanted),
				)
			);
		},

		get is_awaited() {
			return !!this.size?.awaited || this.awaited.includes(this.variant?.id);
		},

		async notify_me() {
			if (this.busy || this.is_awaited || !this.variant) return;
			const { id } = this.variant;
			if (form.is_guest) {
				this.sign_in_to_be_notified(id);
				return;
			}
			await this.save(async () => {
				await commera.products.notify_when_in_stock(id);
				this.awaited = [...this.awaited, id];
			}, 'notify_me');
		},
	});
}

const FLAT_COLOUR = /^#([0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;

// The window of a card whose product has several sizes. `choices` holds what get_choice answered, {product, page}: one,
// under a new `turn` each time, so that a product opened again starts with no size chosen.
function card_choice() {
	return {
		open: false,
		choices: [],
		turns: 0,
		reading: false,
		failure: '',
		on_added: null,

		show({ choice, on_added }) {
			this.on_added = on_added;
			this.draw(choice);
			this.open = true;
		},

		draw(choice) {
			this.failure = '';
			this.turns++;
			this.choices = [{ ...choice, turn: this.turns }];
		},

		close() {
			this.open = false;
		},

		// Another colour is another product: the window reads it and stays open.
		async change_product(handle) {
			if (this.reading || handle === this.choices[0].product.handle) return;
			this.reading = true;
			try {
				this.draw(await commera.products.get_choice(handle));
				this.$nextTick(() => this.$refs.panel.focus());
			} catch (error) {
				this.failure = error.message;
			} finally {
				this.reading = false;
			}
		},

		finish() {
			this.close();
			this.on_added?.();
		},
	};
}

function card_choice_form({ product, page }) {
	const form = sized_form(
		product_form({ ...product, is_guest: is_visitor() }),
		page,
	);
	const { notify_me } = form; // extend_component writes over it
	return extend_component(form, {
		// Upstream's page watches its button and writes its address: a window has neither.
		init() {},
		note_variant() {},

		// The cart stays closed: the window leaves the place to the list, and the card says it is done.
		announce_added() {
			globalThis.dispatchEvent(new CustomEvent('added-to-cart'));
			this.$dispatch('choice-added');
		},

		// The page of the product finishes the request and shows it, size by size.
		sign_in_to_be_notified(item_code) {
			const url = new URL(product_url(product), location.href);
			url.searchParams.set('variant', item_code);
			url.searchParams.set('notify_me', '1');
			this.$dispatch('open-auth', { redirect: url.pathname + url.search });
		},

		// Before a size is chosen, the window says what the card said: its price, and that nothing is left to buy.
		get compare_at_price() {
			const shown =
				this.variant ??
				product.variants.find((variant) => variant.price === this.price);
			return shown?.compare_at_price > this.price
				? shown.compare_at_price
				: null;
		},

		get closed() {
			if (this.variant) return !!(this.size?.sold || this.size?.notify);
			return product.variants.every(({ id }) => page.sizes[id]?.notify);
		},

		async notify_me() {
			this.missing_option = !this.variant;
			await notify_me.call(this);
		},

		// The option a colour is chosen from leads to other products; the others pick a size of this one.
		get colour_option() {
			return product.options.find((option) =>
				option.values.some((value) => value.handle),
			);
		},

		has_dot({ swatch }) {
			return !!swatch?.image || FLAT_COLOUR.test(swatch?.color ?? '');
		},
	});
}

// The view of a list

function view_choice(opening) {
	return {
		view: document.documentElement.dataset.view ?? opening,

		choose_view(view) {
			this.view = view;
			document.documentElement.dataset.view = view;
			write_memory(VIEW_KEY, view);
		},
	};
}

// What this device remembers

function read_memory(key, fallback) {
	try {
		return JSON.parse(localStorage.getItem(key)) ?? fallback;
	} catch {
		return fallback; // a browser that keeps nothing, or a value no longer read
	}
}

function write_memory(key, value) {
	try {
		if (value === null) localStorage.removeItem(key);
		else localStorage.setItem(key, JSON.stringify(value));
	} catch {
		// A browser that keeps nothing: the page works without.
	}
}

function read_words(key) {
	const words = read_memory(key, []);
	return Array.isArray(words)
		? words.filter((word) => typeof word === 'string')
		: [];
}

// The newest first, each once.
function remember(key, word, limit) {
	if (!word) return;
	const others = read_words(key).filter((other) => other !== word);
	write_memory(key, [word, ...others].slice(0, limit));
}

// The page of a product names it (pages/products/details.html).
function get_current_product() {
	return document.querySelector('[data-seen-product]')?.dataset.seenProduct;
}

function read_seen() {
	const current = get_current_product();
	return read_words(SEEN_KEY).filter((handle) => handle !== current);
}

function remember_search(words) {
	const asked = words.trim().replace(/\s+/g, ' ');
	if (!asked || asked.length > LONGEST_SEARCH) return;
	const searches = read_words(SEARCHES_KEY).filter(
		(other) => other.toLowerCase() !== asked.toLowerCase(),
	);
	write_memory(SEARCHES_KEY, searches);
	remember(SEARCHES_KEY, asked, SEARCHES_LIMIT);
}

// In the search window: the last searches and the last products seen.
function search_memory() {
	return {
		searches: [],
		seen: [],

		search_url(words) {
			return commera.url(`/products?search=${encodeURIComponent(words)}`);
		},

		async read_memories() {
			this.searches = read_words(SEARCHES_KEY);
			const handles = read_seen();
			try {
				this.seen = handles.length
					? await commera.products.get_seen(handles, SEEN_IN_SEARCH)
					: [];
			} catch {
				this.seen = []; // what was seen is never worth an error
			}
		},

		forget_search(words) {
			this.searches = this.searches.filter((other) => other !== words);
			write_memory(SEARCHES_KEY, this.searches);
		},

		forget_searches() {
			this.searches = [];
			write_memory(SEARCHES_KEY, null);
		},

		forget_seen() {
			this.seen = [];
			write_memory(SEEN_KEY, null);
			globalThis.dispatchEvent(new CustomEvent('seen-forgotten'));
		},
	};
}

// The section "Recently viewed": the server draws the cards, this device says which.
function seen_products(limit) {
	return {
		cards: '',
		in_editor: false,

		async init() {
			this.in_editor = !!this.$root.closest('[data-commera-section]');
			const handles = read_seen();
			if (!handles.length) return;
			try {
				this.cards = await commera.products.draw_seen(handles, limit);
			} catch {
				this.cards = ''; // what was seen is never worth an error
			}
		},

		forget() {
			this.cards = '';
			write_memory(SEEN_KEY, null);
		},
	};
}

document.addEventListener('alpine:init', () => {
	Alpine.data('product_card', product_card);
	Alpine.data('card_choice', card_choice);
	Alpine.data('card_choice_form', card_choice_form);
	Alpine.data('view_choice', view_choice);
	Alpine.data('search_memory', search_memory);
	Alpine.data('seen_products', seen_products);
	remember(SEEN_KEY, get_current_product(), SEEN_LIMIT);
});
document.addEventListener('alpine:initialized', finish_asked_change);
