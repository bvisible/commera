//// Neoffice — added file (no upstream equivalent)
// What the Neoffice shop adds to the components of storefront.js, which is loaded just before. A component of upstream's
// keeps its text there and is completed here, under its own name: `extend_component`.

// `own(state, ...given)` is laid over what the component returns. Copied as it is written: a getter spread into an object
// would be read once.
function extend_component(component, own) {
	return (...given) => {
		const state = component(...given);
		const added = own(state, ...given);
		return Object.defineProperties(
			state,
			Object.getOwnPropertyDescriptors(added),
		);
	};
}

// A member of upstream's component, called on the live one: `inherited(state)` is read before ours is laid over it.
function inherited(state) {
	const members = Object.getOwnPropertyDescriptors(state);
	return {
		get: (name, self) => members[name].get.call(self),
		call: (name, self, ...given) => members[name].value.apply(self, given),
	};
}

// What the lines of a cart come to, before what is taken off and before the total is rounded: the subtotal of the cart page
// (`order_summary` of storefront.js).
function cart_subtotal(cart) {
	return (
		cart?.items_total ??
		(cart?.discounts ?? []).reduce(
			(subtotal, discount) => subtotal + discount.amount,
			cart?.total ?? 0,
		)
	);
}

// A change to a line of the cart (the `cart` store). In a cart open in two tabs, a line taken out in the other one is no
// failure: the cart is read again and the shopper is told, where the key of the line was shown over a line that stayed.
async function save_cart_change(store, change, action) {
	store.cart_read_again = undefined;
	await save_change(
		store,
		async () => {
			try {
				await change();
			} catch (error) {
				if (error.status !== 404) throw error;
				const shown = store.cart;
				const read = await commera.cart.get();
				// Another change answered meanwhile: its cart is the newer one.
				if (store.cart === shown) store.cart = read;
				store.cart_read_again = store.cart;
				// The header of a site made with the builder counts the cart by this event alone.
				globalThis.dispatchEvent(
					new CustomEvent('commera:cart-updated', { detail: store.cart }),
				);
			}
		},
		action,
	);
}

// Said over the cart that was read again (none is left when its cookie is gone), and no longer once that one changes.
function cart_line_gone(store) {
	return store.cart === store.cart_read_again;
}

// What is bought, in one text to compare: each article and how many of it, whatever the order.
function list_articles(lines) {
	return lines
		.map(({ item_code, qty }) => `${item_code} ${qty}`)
		.sort()
		.join();
}

// What the payment waits for is told apart: a price that is asked for, a market that does not sell.
function is_blocked_by_a_price(store) {
	return (store.cart?.lines ?? []).some(
		(line) => !store.can_order(line) && line.price_on_request,
	);
}

function is_blocked_by_a_market(store) {
	return (store.cart?.lines ?? []).some(
		(line) => !store.can_order(line) && !line.price_on_request,
	);
}

// This theme's checkout told nobody that a shopper had reached it, so the funnel read
// 0 at « Checkout » next to the orders placed. Once per page: `init` reads the checkout once. A shopper who arrives
// for the first time has no checkout before their address: their cart says what they come with.
async function track_begin_checkout(state) {
	const cart = state ? null : await commera.cart.get();
	const lines =
		state?.items ?? (cart?.lines ?? []).filter((line) => line.selected);
	if (!lines.length) return;
	const currency = (state ?? cart).currency;
	const value =
		Number.parseFloat(cart ? cart.total : state.summary?.total) || 0;
	const codes = lines.map((line) => line.item_code);

	if (typeof globalThis.fbq === 'function') {
		globalThis.fbq('track', 'InitiateCheckout', {
			content_ids: codes,
			content_type: 'product',
			num_items: lines.length,
			value,
			currency: currency || globalThis.fb_currency,
		});
	}
	if (typeof globalThis.gtag === 'function') {
		globalThis.gtag('event', 'begin_checkout', {
			currency: currency || globalThis.ga4_currency,
			value,
			items: lines.map((line) => ({
				item_id: line.item_code,
				quantity: line.qty,
			})),
		});
	}
	if (typeof globalThis.lsAnalytics?.track === 'function') {
		globalThis.lsAnalytics.track('begin_checkout', {
			value,
			currency: currency || globalThis.ls_currency,
			qty: lines.length,
			items: lines.map((line) => ({
				item_code: line.item_code,
				qty: line.qty,
			})),
		});
	}
}

// A picture as a JPEG data URL of at most 1600 px (the photos of a return request).
async function shrink_photo(file) {
	const picture = await createImageBitmap(file, {
		imageOrientation: 'from-image',
	});
	const scale = Math.min(1, 1600 / Math.max(picture.width, picture.height));
	const canvas = document.createElement('canvas');
	canvas.width = Math.round(picture.width * scale);
	canvas.height = Math.round(picture.height * scale);
	const paper = canvas.getContext('2d');
	paper.fillStyle = '#fff'; // a JPEG has no transparency: a cut-out picture would turn black
	paper.fillRect(0, 0, canvas.width, canvas.height);
	paper.drawImage(picture, 0, 0, canvas.width, canvas.height);
	picture.close?.();
	return canvas.toDataURL('image/jpeg', 0.82);
}

// The reviews of the product page: read, write one, change your own.
function neo_reviews({ variant, page }) {
	return {
		...page,
		variant,
		writing: false,
		sent: false,
		busy: false,
		loading: false,
		error: '',
		load_error: '',
		form: { rating: 0, review_title: '', comment: '' },

		percent(star) {
			return this.review_count
				? Math.round(((this.histogram[star] || 0) * 100) / this.review_count)
				: 0;
		},

		open_form() {
			this.form = {
				rating: this.my_review?.rating || 0,
				review_title: this.my_review?.review_title || '',
				comment: this.my_review?.comment || '',
			};
			this.error = '';
			this.writing = true;
		},

		async send() {
			this.busy = true;
			this.error = '';
			try {
				if (this.my_review) {
					// A changed review waits for the shop again, so it leaves the list.
					const changed = await commera.reviews.update(
						this.my_review.name,
						this.form,
					);
					Object.assign(this, changed);
				} else {
					const name = await commera.reviews.submit(variant, this.form);
					this.my_review = { name, ...this.form, is_published: false };
				}
				this.writing = false;
				this.sent = true;
			} catch (error) {
				this.error = error.message;
			} finally {
				this.busy = false;
			}
		},

		async load_more() {
			this.loading = true;
			this.load_error = '';
			try {
				const next = await commera.reviews.list(variant, this.reviews.length);
				this.reviews = this.reviews.concat(next.reviews);
				this.total = next.total;
			} catch (error) {
				this.load_error = error.message;
			} finally {
				this.loading = false;
			}
		},
	};
}

// Infinite scroll: the next page of a list is added under this one as the shopper nears
// its end. The page links stay in the HTML for search engines, and come back if a load fails.
function listing_scroll() {
	return {
		busy: false,
		observer: null,
		// How many pages of the list are on screen.
		loaded: 1,

		init() {
			const pages = this.$root.querySelector('[data-pagination]');
			if (!pages?.querySelector('a[rel="next"]')) return;
			// A visit that starts further down keeps its page links: nothing else leads back up.
			pages.hidden =
				pages.querySelector('[aria-current="page"]')?.textContent.trim() ===
				'1';
			this.observer = new IntersectionObserver(
				(entries) => {
					if (entries.some((entry) => entry.isIntersecting)) this.load();
				},
				{ rootMargin: '600px 0px' },
			);
			// The place is kept as it moves, for the way back and for a reload.
			this.$root.addEventListener('click', (event) => {
				if (event.target.closest('[data-product-grid] a')) this.remember();
			});
			// Saved once the scrolling pauses.
			globalThis.addEventListener(
				'scroll',
				() => {
					clearTimeout(this.timer);
					this.timer = setTimeout(() => this.remember(), 200);
				},
				{ passive: true },
			);
			this.restore();
		},

		// Back from a product page: load what had been loaded, then go where the shopper was.
		remember() {
			// Not while the pages are being loaded back.
			if (this.restoring) return;
			history.scrollRestoration = this.loaded > 1 ? 'manual' : 'auto';
			const state = { listingPages: this.loaded, listingScroll: scrollY };
			history.replaceState({ ...history.state, ...state }, '');
		},

		async restore() {
			const { listingPages = 1, listingScroll = 0 } = history.state ?? {};
			// Page one alone is left to the browser.
			if (listingPages > 1) {
				this.restoring = true;
				const start = scrollY;
				while (this.loaded < listingPages && (await this.load()));
				// A shopper who has moved in the meantime is left where they are.
				if (scrollY === start) globalThis.scrollTo(0, listingScroll);
				this.restoring = false;
			}
			this.observer.observe(this.$refs.end);
		},

		destroy() {
			this.observer?.disconnect();
		},

		async load() {
			const next = this.$root.querySelector('[data-pagination] a[rel="next"]');
			// False: nothing was added.
			if (this.busy || !next) return false;
			this.busy = true;
			try {
				const response = await fetch(next.href, { credentials: 'same-origin' });
				if (!response.ok) throw new Error(response.status);
				const page = new DOMParser().parseFromString(
					await response.text(),
					'text/html',
				);
				const cards = [...page.querySelector('[data-product-grid]').children];
				for (const image of cards.flatMap((card) => [
					...card.querySelectorAll('img'),
				])) {
					image.loading = 'lazy';
					image.removeAttribute('fetchpriority');
				}
				this.$root.querySelector('[data-product-grid]').append(...cards);
				const pages = this.$root.querySelector('[data-pagination]');
				const following = page.querySelector('[data-pagination]');
				following.hidden = pages.hidden;
				pages.replaceWith(following);
				// One more page on screen.
				this.loaded += 1;
				this.busy = false;
				// Observed again, so that a short page that leaves the end in sight loads the next one.
				this.observer.disconnect();
				if (following.querySelector('a[rel="next"]')) {
					this.observer.observe(this.$refs.end);
				}
				// See restore().
				return true;
			} catch {
				this.busy = false;
				this.observer.disconnect();
				this.$root.querySelector('[data-pagination]').hidden = false;
				// See restore().
				return false;
			}
		},
	};
}

// A Swiss address is completed from the federal address register (GeoAdmin, no key). The request
// leaves the visitor's browser only once they type in the street of a Swiss address, and carries only that text.
const SWITZERLAND = 'Switzerland';
const GEOADMIN_SEARCH_URL =
	'https://api3.geo.admin.ch/rest/services/api/SearchServer';
const GEOADMIN_DELAY = 300;
const GEOADMIN_MIN_LENGTH = 3;

// The preferred address of a kind, when the shop names one the shopper still has.
function preferred_address(config, kind) {
	const name = config.preferred?.[kind];
	return config.saved_addresses.includes(name)
		? name
		: config.saved_addresses[0] ?? 'new';
}

function join_street(street, number) {
	const line = (street ?? '').trim();
	const house = (number ?? '').trim();
	if (!house || line === house || line.endsWith(` ${house}`)) {
		return line;
	}
	return `${line} ${house}`.trim();
}

function plain_text(value) {
	return (value ?? '')
		.normalize('NFD')
		.replace(/\p{M}/gu, '')
		.trim()
		.toLowerCase();
}

// The listed spelling of a canton typed as a code (VD) or with its accents (Genève).
function canton_name(swiss, value) {
	const key = plain_text(value);
	const found = key
		? Object.entries(swiss?.cantons ?? {}).find(
				([code, name]) =>
					code.toLowerCase() === key || plain_text(name) === key,
		  )
		: null;
	return found ? found[1] : value ?? '';
}

// One suggestion of the register, as address fields. Its label reads "Rue du Midi 10 <b>1003 Lausanne</b>".
function parse_geoadmin_address(result, cantons) {
	const attrs = result?.attrs;
	if (attrs?.origin !== 'address') {
		return null;
	}
	const label = /^(.*?)\s*<b>\s*(\d{4})\s+(.*?)\s*<\/b>\s*$/i.exec(
		attrs.label ?? '',
	);
	if (!label) {
		return null;
	}
	const [, line, pincode, city] = label;
	const split =
		/^(.*?)[,\s]+(\d+(?:\.\d+)?[A-Za-z]{0,2}(?:[-/]\d+[A-Za-z]{0,2})*)$/.exec(
			line,
		);
	const code = /\bch\s+([a-z]{2})\s*$/i
		.exec(attrs.detail ?? '')?.[1]
		?.toUpperCase();
	const street = (split ? split[1] : line).trim();
	const house_number = split ? split[2] : '';
	return {
		street,
		house_number,
		pincode,
		city,
		state: cantons?.[code] ?? '',
		text: `${join_street(street, house_number)}, ${pincode} ${city}`,
	};
}

function blank_geo() {
	return { items: [], open: false, active: -1, request: 0, timer: null };
}

function geo_close(geo) {
	if (geo.timer) {
		clearTimeout(geo.timer);
		geo.timer = null;
	}
	geo.request += 1;
	geo.items = [];
	geo.open = false;
	geo.active = -1;
}

// Called as the shopper types in the street field: asks the register once they pause.
function geo_input(geo, swiss, form) {
	if (geo.timer) {
		clearTimeout(geo.timer);
		geo.timer = null;
	}
	const text = (form.address_line1 ?? '').trim();
	if (
		!swiss ||
		form.country !== SWITZERLAND ||
		text.length < GEOADMIN_MIN_LENGTH
	) {
		geo_close(geo);
		return;
	}
	geo.timer = setTimeout(() => geo_search(geo, swiss, text), GEOADMIN_DELAY);
}

async function geo_search(geo, swiss, text) {
	geo.request += 1;
	const request = geo.request;
	try {
		const params = new URLSearchParams({
			searchText: text,
			type: 'locations',
			origins: 'address',
			limit: '8',
		});
		const response = await fetch(`${GEOADMIN_SEARCH_URL}?${params}`, {
			credentials: 'omit',
			referrerPolicy: 'no-referrer',
		});
		if (!response.ok) {
			throw new Error(String(response.status));
		}
		const { results } = await response.json();
		if (request !== geo.request) {
			return;
		}
		geo.items = (results ?? [])
			.map((result) => parse_geoadmin_address(result, swiss.cantons))
			.filter(Boolean);
		geo.active = -1;
		geo.open = geo.items.length > 0;
	} catch {
		// The suggestions only help: without them the shopper types the address.
		if (request === geo.request) {
			geo_close(geo);
		}
	}
}

function geo_pick(geo, swiss, form, item) {
	form.address_line1 = swiss.house_number
		? item.street
		: join_street(item.street, item.house_number);
	if (swiss.house_number) {
		form.house_number = item.house_number;
	}
	form.city = item.city;
	form.pincode = item.pincode;
	form.state = item.state || form.state;
	geo_close(geo);
}

function geo_move(geo, step) {
	if (!geo.open) {
		return;
	}
	const next = geo.active + step;
	geo.active = next < 0 ? geo.items.length - 1 : next % geo.items.length;
}

// Return picks the highlighted suggestion; with none highlighted it submits the form as usual.
function geo_enter(geo, swiss, form, event) {
	const item = geo.open ? geo.items[geo.active] : null;
	if (item) {
		event.preventDefault();
		geo_pick(geo, swiss, form, item);
	}
}

// The gateways that draw their form in the page (commera_swiss_payments/actions.py).
const STRIPE_SCRIPT = 'https://js.stripe.com/v3/';
const payment_scripts = new Map();
// What Payrexx calls a payment that took nothing.
const NOT_PAID = new Set([
	'declined',
	'error',
	'cancelled',
	'expired',
	'uncaptured',
]);
const LEAVING_WAIT = 30000; // A window that has not left by then stays: its button works again.
const PROVIDER_WAIT = 8000; // Past it a provider's button is given up: ours pays on its own page.

function load_payment_script(src) {
	if (!payment_scripts.has(src)) {
		const loaded = new Promise((resolve, reject) => {
			const script = document.createElement('script');
			script.src = src;
			script.onload = resolve;
			script.onerror = () => {
				payment_scripts.delete(src);
				script.remove();
				reject(new Error('payment script'));
			};
			document.head.append(script);
		});
		payment_scripts.set(src, loaded);
	}
	return payment_scripts.get(src);
}

function within(delay, answer) {
	return Promise.race([
		answer,
		new Promise((_resolve, reject) =>
			setTimeout(() => reject(new Error('too slow')), delay),
		),
	]);
}

// An amount as Stripe counts it: 47.00 CHF is 4700, 1000 JPY is 1000.
function in_smallest_unit(amount, currency) {
	const { maximumFractionDigits } = new Intl.NumberFormat('en', {
		style: 'currency',
		currency,
	}).resolvedOptions();
	return Math.round(amount * 10 ** maximumFractionDigits);
}

// Stripe draws its fields in a frame of its own, which no sheet of ours reaches: they take the look of the shop's from here.
function stripe_look() {
	const styles = getComputedStyle(document.documentElement);
	const token = (name, fallback) =>
		styles.getPropertyValue(name).trim() || fallback;
	const ink = token('--ink-gray-9', '#171717');
	const line = token('--outline-gray-3', '#e2e2e2');
	return {
		theme: 'stripe',
		variables: {
			colorPrimary: ink,
			colorText: ink,
			colorTextSecondary: token('--ink-gray-6', '#525252'),
			colorTextPlaceholder: token('--ink-gray-4', '#999999'),
			colorDanger: token('--ink-red-7', '#b52a2a'),
			colorBackground: token('--surface-base', '#ffffff'),
			fontFamily: getComputedStyle(document.body).fontFamily,
			fontSizeBase: '16px',
			borderRadius: token('--radius-lg', '10px'),
		},
		rules: {
			'.Input': { border: `1px solid ${line}`, boxShadow: 'none' },
			'.Input:focus': {
				border: `1px solid ${ink}`,
				boxShadow: `0 0 0 1px ${ink}`,
			},
			'.Label': { color: ink, fontWeight: '500' },
			'.AccordionItem': { border: `1px solid ${line}`, boxShadow: 'none' },
		},
	};
}

// A product whose sizes do not cost the same says « from » before its lowest price, as its card does.
globalThis.typeahead = extend_component(typeahead, (state) => {
	const { money } = state;
	return {
		money: (product) =>
			(product.price_from ?? '{0}').replace('{0}', () => money(product)),
	};
});

globalThis.listing_filters = extend_component(listing_filters, () => ({
	// The side column's boxes sit outside this form (form="listing-filters"), so its events
	// are listened to here; a box shown twice (pills and column) is told to its twin.
	init() {
		this.outside = (event) => {
			const field = event.target;
			// The lookup box of a long list of boxes: it hides, it never sends.
			if (event.type === 'input' && field.matches?.('[data-facet-lookup]')) {
				this.lookup(field);
				return;
			}
			if (field.form !== this.$el || this.$el.contains(field)) return;
			if (event.type === 'input') this.mirror(field);
			else if (!field.closest('[data-apply-later]')) this.apply();
		};
		document.addEventListener('input', this.outside);
		document.addEventListener('change', this.outside);
	},

	destroy() {
		document.removeEventListener('input', this.outside);
		document.removeEventListener('change', this.outside);
	},

	// The boxes of the list whose words hold what was typed stay; a ticked box always stays.
	lookup(field) {
		const text = field.value.trim().toLocaleLowerCase();
		for (const row of field.parentElement.querySelectorAll(
			'[data-facet-row]',
		)) {
			const stays =
				!text ||
				row.dataset.facetText.includes(text) ||
				row.querySelector('input:checked');
			row.classList.toggle('hidden', !stays);
		}
	},

	mirror(field) {
		if (field.type !== 'checkbox' && field.type !== 'number') return;
		for (const twin of this.$el.elements) {
			if (
				twin === field ||
				twin.name !== field.name ||
				twin.type !== field.type
			)
				continue;
			if (field.type === 'number') twin.value = field.value;
			else if (twin.value === field.value) twin.checked = field.checked;
		}
	},
}));

globalThis.product_form = extend_component(product_form, (state, product) => {
	const upstream = inherited(state);
	return {
		// The stock the shopper picked, when two hold the size.
		chosen: null,
		// The gift card: the amount chosen on the page (commera_loyalty).
		gift_amount: product.gift_card?.start ?? null,
		gift_custom: !!product.gift_card && !product.gift_card.amounts.length,
		// A line that takes a choice which prices it, a course's duration (commera/line_choices.py).
		chosen_choice: product.line_choice?.start ?? null,

		// The stocks to choose between, and the one the next line is taken from.
		get sources() {
			return this.variant?.sources ?? [];
		},

		get source() {
			const held = this.sources.filter((source) => source.available);
			return (
				held.find((source) => source.warehouse === this.chosen) ??
				held[0] ??
				null
			);
		},

		// What the chosen stock holds, else what the size holds.
		get available_quantity() {
			return this.source
				? this.source.quantity_available
				: this.variant?.quantity_available;
		},

		// The option of the line's choice that is picked, and the way to pick one.
		get chosen_option() {
			return (
				product.line_choice?.options.find(
					(option) => option.id === this.chosen_choice,
				) ?? null
			);
		},

		pick_choice(index) {
			this.chosen_choice = product.line_choice.options[index].id;
		},

		get price() {
			// A gift card costs the amount chosen.
			if (product.gift_card && this.gift_amount > 0) return this.gift_amount;
			// And a line with a choice costs the price of the option picked.
			if (this.chosen_option) return this.chosen_option.price;
			return upstream.get('price', this);
		},

		// What the line takes to the cart with its size: the stock it comes from, the amount of a gift card, the option
		// picked.
		get line_extras() {
			const attributes = {
				...(product.gift_card && { gift_card_amount: this.gift_amount ?? 0 }),
				...(product.line_choice && {
					[product.line_choice.key]: this.chosen_choice,
				}),
			};
			return {
				...(Object.keys(attributes).length && { attributes }),
				...(this.source && { warehouse: this.source.warehouse }),
			};
		},

		// Upstream opens the cart here; the window of a card closes instead (product_cards.js).
		announce_added() {
			globalThis.dispatchEvent(
				new CustomEvent('open-cart', { detail: { added: true } }),
			);
		},
	};
});

// Upstream sends the code of a link from the page. Here the server puts it on the cart as it draws the
// page (referral_links.py): `refused` is the code it did not take, and why, as the code field says it.
const LINK_CODE_PARAMS = ['coupon', 'cc', 'discount'];

globalThis.order_summary = extend_component(order_summary, (state, refused) => {
	const upstream = inherited(state);
	return {
		code: refused?.code ?? '',
		error: refused?.reason ?? '',

		init() {
			// The checkout folds its summary on a phone: the reason would stay unread.
			if (refused && this.summary_open === false) this.summary_open = true;
			// Every name of the code leaves the address, so a reload does not ask again.
			const url = new URL(globalThis.location.href);
			const named = LINK_CODE_PARAMS.filter((name) =>
				url.searchParams.has(name),
			);
			if (!named.length) return;
			for (const name of named) url.searchParams.delete(name);
			history.replaceState(history.state, '', url);
		},

		// A gift card is typed as a code and has a row of its own, below.
		get discount_codes() {
			return upstream
				.get('discount_codes', this)
				.filter((code_state) => code_state.kind !== 'gift_card');
		},

		// The points and the gift card have a row of their own above.
		get discounts() {
			return upstream
				.get('discounts', this)
				.filter(
					(row) =>
						row.kind !== 'points' &&
						(row.kind !== 'gift_card' || !this.gift_card),
				);
		},

		// The card that pays: what the cart says of it, with what it pays of this summary.
		get gift_card() {
			const is_card = (row) => row.kind === 'gift_card';
			const card = this.cart?.discount_codes?.find(is_card);
			if (!card) return null;
			const rows = this.summary?.discounts ?? this.cart?.discounts ?? [];
			const { amount, left } = rows.find(is_card) ?? {};
			return { ...card, amount, left };
		},

		// The shopper's loyalty points (commera_loyalty).
		// At the checkout the summary, then the chosen method, count the delivery and the fees as the invoice will.
		get loyalty() {
			const loyalty = {
				...this.cart?.loyalty,
				...this.summary?.loyalty,
				...this.method_fee?.loyalty,
			};
			return loyalty.earn || loyalty.usable || loyalty.used ? loyalty : null;
		},

		async use_points(points) {
			await save_change(this, () => commera.cart.use_points(points), 'points');
		},

		// The VAT in the surcharge of the chosen method is in the price too.
		get tax_summary() {
			const summary = upstream.get('tax_summary', this);
			return this.method_fee
				? { ...summary, included: this.method_fee.included_tax }
				: summary;
		},
	};
});

// What Payrexx's page says to the one that frames it; {} for anything else.
function read_payrexx(data) {
	try {
		return JSON.parse(data).payrexx ?? {};
	} catch {
		return {};
	}
}

globalThis.checkout = extend_component(checkout, (state, config) => {
	const upstream = inherited(state);
	// PayPal's sessions and the refusal of our own server, kept out of Alpine: its proxies break the SDK's objects.
	// A method has two: `account`, PayPal's window, and `card` where PayPal takes a card from a buyer without account.
	const provider_sessions = new Map();
	const provider_loads = new Map();
	const provider_offers = new Set();
	let open_card = null;
	const provider_payments = new Map();
	let provider_refusal = null;
	let provider_approved = false;
	// Stripe's own objects for the fields drawn in the page: { stripe, elements, element, box, ways, drawn }.
	let card = null;
	let wallee = null; // Its fields, on the payment they were drawn for
	let leaving = null; // The payment this window is being left for
	let last_drawing = 0;
	let last_read = 0;
	// Who hears the provider's page framed in ours.
	let page_listener = null;
	// Where the buyer goes once that page has said it took the money.
	let paid_at = null;
	return {
		// The shopper's preferred addresses first, else the first saved one.
		choices: {
			shipping: preferred_address(config, 'shipping'),
			billing: preferred_address(config, 'billing'),
		},
		// Who comes for an order collected in store.
		forms: {
			...state.forms,
			collector: { first_name: '', last_name: '', phone: '' },
		},
		phones: {
			...state.phones,
			collector: blank_phone(country_code(config, config.country)),
		},
		// The Swiss address form (localization/street.py) and its GeoAdmin suggestions.
		swiss: config.swiss ?? null,
		geo: { shipping: blank_geo(), billing: blank_geo() },

		// Gift cards, a course: the cart says it has no delivery at all, not a free one (shipping/cart_delivery.py),
		// and says so before any address is typed. The only address asked is then the one to bill.
		get nothing_to_ship() {
			const cart = this.$store?.cart.cart;
			return Boolean(cart) && cart.delivery_from === undefined;
		},

		// What the order summary calls it: as chosen on the page, or as saved.
		get is_pickup() {
			return this.editing_address
				? this.delivery_method === 'pickup'
				: Boolean(this.state?.is_store_pickup);
		},

		async init() {
			// The cart changed beside the page: what is left has no delivery any more, or has one again.
			// (A cart read again without that change tells it too, and what the buyer was typing was lost.)
			this.$watch('nothing_to_ship', (now, before) => {
				if (now === before) return;
				if (this.state) this.restore_state();
				else this.choose_delivery();
			});
			// The total moves while the page is busy with what moved it: read again once it is over.
			for (const moved of ['total', 'busy']) {
				this.$watch(moved, () => this.follow_the_total());
			}
			this.$watch('state', () => this.follow_the_cart());
			this.choose_delivery();
			await upstream.call('init', this);
		},

		// Before any address is typed: a shop that delivers nothing hands the order over (shipping/collected.py), and an
		// order with nothing to ship is only billed.
		choose_delivery() {
			if (!this.config.collects_only) return;
			this.delivery_method = this.nothing_to_ship ? 'ship' : 'pickup';
		},

		restore_state() {
			upstream.call('restore_state', this);
			if (!this.nothing_to_ship) {
				// A cart given an address before the shop stopped delivering has its place to choose.
				if (this.config.collects_only && !this.state.is_store_pickup) {
					this.delivery_method = 'pickup';
					this.editing_address = true;
				}
				return;
			}
			// The last article to carry was taken out: what is left is not collected in store, nor sent elsewhere.
			const { is_store_pickup, billing_address, shipping_address } = this.state;
			const billed = billing_address ?? shipping_address;
			this.delivery_method = 'ship';
			this.billing_same = true;
			if (billed) this.restore_address('shipping', billed);
			this.editing_address = Boolean(is_store_pickup) || !billed;
		},

		get address_recap() {
			const { billing_address, shipping_address } = this.state ?? {};
			return this.nothing_to_ship &&
				billing_address &&
				billing_address.name !== shipping_address?.name
				? billing_address.lines.join(', ')
				: upstream.get('address_recap', this);
		},

		// The person already named on the cart, else whoever is signed in.
		prefill_collector() {
			const form = this.forms.collector;
			if (form.first_name) return;
			const saved = this.state?.collector;
			const [first_name, ...rest] = (saved?.name ?? '').split(' ');
			const known = saved
				? { first_name, last_name: rest.join(' '), phone: saved.phone }
				: this.config.collector ?? {};
			Object.assign(form, {
				first_name: known.first_name || '',
				last_name: known.last_name || '',
				phone: known.phone || '',
			});
			this.restore_phone('collector', {
				country: this.config.country,
				phone: known.phone,
			});
		},

		// The Swiss address form of one address (street and number, NPA, canton, suggestions).
		swiss_form(kind) {
			return Boolean(this.swiss) && this.forms[kind].country === SWITZERLAND;
		},

		geo_input(kind) {
			geo_input(this.geo[kind], this.swiss, this.forms[kind]);
		},

		geo_enter(kind, event) {
			geo_enter(this.geo[kind], this.swiss, this.forms[kind], event);
		},

		geo_move(kind, step) {
			geo_move(this.geo[kind], step);
		},

		geo_pick(kind, item) {
			geo_pick(this.geo[kind], this.swiss, this.forms[kind], item);
		},

		geo_close(kind) {
			geo_close(this.geo[kind]);
		},

		// The checkout takes the street and its number as one line; the Address splits them again.
		address_input(kind) {
			const given = upstream.call('address_input', this, kind);
			if (this.choices[kind] !== 'new') return given;
			const { house_number, ...form } = given;
			if (this.swiss?.house_number && this.swiss_form(kind)) {
				form.address_line1 = join_street(form.address_line1, house_number);
			}
			return form;
		},

		show_payment_methods(payment_methods) {
			upstream.call('show_payment_methods', this, payment_methods);
			this.open_the_card();
			this.offer_provider_cards();
		},

		// The merchant put the card first: its fields are there without a click. A method that costs more, or that asks for
		// something else, waits for the choice of the buyer.
		open_the_card() {
			const [first] = this.payment_methods;
			if (
				first &&
				!this.payment_method &&
				!this.needs_shipping_option &&
				!this.summary?.method_fees?.[first.id] &&
				this.config.provider_fields?.[first.id]
			) {
				this.payment_method = first.id;
			}
		},

		// An invoice of the account opens its own payment (invoice_payment).
		start_payment(input) {
			return commera.checkout.start_payment(input);
		},

		// Named apart from the form's own state: an invoice's payment has no cart to block it.
		get cart_blocks_payment() {
			return this.$store.cart.has_unavailable;
		},

		// What every way to pay sends, moved out of pay() for PayPal's button.
		payment_input() {
			return {
				payment_method: this.payment_method,
				expected_version: this.state.version,
				expected_total: this.total,
				// What the page said under the email address, kept on the order
				follow_up_notice: Boolean(this.config.follow_up_notice),
				// Only a template with the frame can draw a form; and without PayPal's button, PayPal's own
				// page is asked for, the one that shows a card form.
				draws_payment_form:
					Boolean(this.$refs.payment_frame) &&
					!(
						this.provider_button && !provider_sessions.has(this.payment_method)
					) &&
					// Without Stripe's fields, Stripe's own page takes the card.
					!(this.provider_fields && !this.card_fields_ready),
				payment_phone: this.collects_phone
					? this.payment_phone.trim()
					: undefined,
			};
		},

		// A method paid by its provider's own button (PayPal, JavaScript SDK v6). The amount, the fee and
		// the rules stay the server's: the page only hands over the id of the order the server opened.
		provider_button_ready: false,
		provider_button_loading: false,
		// The methods whose provider also takes a card in the page, and which of its two buttons was clicked.
		provider_cards: [],
		provider_choice: 'account',

		get provider_button() {
			return this.$refs.payment_frame
				? this.config.provider_buttons?.[this.payment_method] ?? null
				: null;
		},

		get shows_provider_button() {
			return Boolean(
				this.provider_button &&
					this.provider_button_ready &&
					!this.payment_form &&
					!this.needs_shipping_option &&
					!this.delivery_unavailable &&
					!this.cart_blocks_payment, // See its definition
			);
		},

		// PayPal's second button, for a card alone.
		get shows_provider_card() {
			return (
				this.shows_provider_button &&
				this.provider_cards.includes(this.payment_method)
			);
		},

		// A method whose card is typed in its own line, in Stripe's or Wallee's fields, drawn as soon as it is chosen.
		card_fields_ready: false,
		wallee_choices: [],
		wallee_choice: null,

		get provider_fields() {
			return this.$refs.payment_frame
				? this.config.provider_fields?.[this.payment_method] ?? null
				: null;
		},

		// `told`: what the server says the fields must be, what Stripe's take or Wallee's whole form; else read here.
		async prepare_card_fields(told) {
			const method = this.payment_method;
			const given = this.provider_fields;
			const drawing = ++last_drawing;
			this.provider_button_loading = true;
			const drawn =
				given.provider === 'wallee'
					? this.draw_wallee_fields(method, told)
					: this.draw_card_fields(method, given, told ?? this.card_ways(given));
			const is_drawn = await drawn.then(
				() => true,
				() => false, // a blocked script, a slow line: see payment_input
			);
			// The buyer may have picked another method meanwhile, or this one again.
			if (method !== this.payment_method || drawing !== last_drawing) return;
			this.provider_button_loading = false;
			this.card_fields_ready = is_drawn;
		},

		// TWINT has a least and a most: a code or another delivery may bring it in, or take it away.
		async follow_the_total() {
			// Another method was just chosen: its own fields, or none, are on their way.
			if (!this.provider_fields || !this.card_fields_ready || this.busy) return;
			if (this.provider_fields.provider !== 'stripe') return; // Wallee is told as it is paid
			const ways = this.card_ways(this.provider_fields);
			if (ways.join() !== card.ways.join())
				await this.prepare_card_fields(ways);
		},

		card_amount() {
			const currency = this.state.currency;
			return {
				amount: Math.max(in_smallest_unit(this.total, currency), 1),
				currency: currency.toLowerCase(),
			};
		},

		// What the fields take: the server says the same of the same amount (neoffice_stripe.py, list_ways).
		card_ways({ twint }) {
			const { amount, currency } = this.card_amount();
			const takes_twint =
				twint?.currency.toLowerCase() === currency &&
				amount >= twint.least &&
				amount <= twint.most;
			return takes_twint ? ['card', 'twint'] : ['card'];
		},

		// In the line of the method: Stripe and Wallee may both be offered.
		async find_card_box(method) {
			await this.$nextTick();
			return [...this.$root.querySelectorAll('[data-card-fields]')].find(
				(box) => box.dataset.cardFields === method,
			);
		},

		async draw_card_fields(method, given, ways) {
			await within(PROVIDER_WAIT, load_payment_script(STRIPE_SCRIPT));
			const box = await this.find_card_box(method);
			// Back on the card: what was typed is still there, or its fields are on their way.
			if (card?.box === box && card.ways.join() === ways.join()) {
				return card.drawn;
			}
			card?.element.destroy();
			card = null;
			const stripe = globalThis.Stripe(given.publishable_key);
			const elements = stripe.elements({
				mode: 'payment',
				...this.card_amount(),
				paymentMethodTypes: ways,
				locale: given.locale,
				appearance: stripe_look(),
			});
			const element = elements.create('payment', {
				layout:
					ways.length > 1
						? {
								type: 'accordion',
								radios: 'always',
								spacedAccordionItems: false,
						  }
						: 'tabs',
				paymentMethodOrder: ways,
				// The checkout has asked for the address already: it goes with the payment.
				fields: {
					billingDetails: {
						address: { country: 'never', postalCode: 'never' },
					},
				},
				wallets: { link: 'never' },
			});
			const ready = new Promise((resolve, reject) => {
				element.on('ready', resolve);
				element.on('loaderror', () => reject(new Error('payment fields')));
			});
			const drawn = within(PROVIDER_WAIT, ready);
			const fields = { stripe, elements, element, box, ways, drawn };
			card = fields;
			element.mount(box);
			try {
				await drawn;
			} catch (error) {
				if (card === fields) {
					card = null;
					element.destroy();
				}
				throw error;
			}
		},

		// The transaction Wallee draws on: of the cart, opened by our server (wallee_fields.py).
		open_fields(method) {
			return commera.payment_fields.open(method);
		},

		// `form`: the payment's own, when it is not the one the fields were drawn on.
		async draw_wallee_fields(method, form) {
			const box = await this.find_card_box(method);
			// Back on Wallee: what was typed is still there, or its fields are on their way.
			if (!form && wallee?.box === box) return wallee.drawn;
			const fields = { box };
			wallee = fields;
			const draw = async () => {
				const given = form ?? (await this.open_fields(method));
				if (!given) throw new Error('payment fields');
				await load_payment_script(given.script_url);
				fields.transaction = given.transaction;
				fields.make = globalThis.IframeCheckoutHandler;
				if (wallee !== fields) return; // Another drawing has begun
				this.wallee_choices = given.methods;
				await this.draw_wallee_choice(given.methods[0].id);
			};
			fields.drawn = within(PROVIDER_WAIT, draw());
			try {
				await fields.drawn;
			} catch (error) {
				if (wallee === fields) {
					wallee = null;
					box.replaceChildren();
				}
				throw error;
			}
		},

		// Wallee draws one of its methods at a time. The height it tells says that its fields are there: a frame the browser
		// blocks tells none. It tells 0 first, and nothing more to a window nobody looks at until they come back to it.
		draw_wallee_choice(id) {
			const fields = wallee;
			this.wallee_choice = id;
			fields.box.replaceChildren();
			fields.handler = fields.make(id);
			return new Promise((resolve) => {
				fields.handler.setHeightChangeCallback((height) => {
					if (Number(height) || document.hidden) resolve();
				});
				fields.handler.setValidationCallback((answer) =>
					fields.answered?.(answer),
				);
				fields.handler.create(fields.box);
			});
		},

		async pay_with_wallee_fields() {
			const fields = wallee;
			const { handler } = fields; // The one checked is the one sent
			const method = this.payment_method;
			const total = this.total;
			this.step = 'payment';
			let is_leaving = false;
			let refusal = null;
			await save_change_and_leave(
				this,
				async () => {
					const answer = await within(
						PROVIDER_WAIT,
						new Promise((resolve) => {
							fields.answered = resolve;
							handler.validate();
						}),
					).catch(() => {
						// Fields that no longer answer: the next click goes by Wallee's own page.
						if (wallee === fields) {
							wallee = null;
							this.card_fields_ready = false;
						}
						throw new Error(this.$refs.payment_frame.dataset.unreadable);
					});
					// What is missing is said in the fields.
					if (!answer.success) throw new Error(answer.errors?.join(' ') ?? '');
					const session = await this.open_payment_of(method, total).catch(
						(error) => {
							refusal = error;
							throw error;
						},
					);
					if (session.action !== 'embed') {
						is_leaving = true;
						globalThis.location.assign(session.redirect_url);
						return;
					}
					// Another window paid with these fields, or gave up: what was typed in them pays nothing any more.
					if (session.embed.transaction !== fields.transaction) {
						if (method === this.payment_method) {
							await this.prepare_card_fields(session.embed);
						}
						throw new Error(this.$refs.payment_frame.dataset.unreadable);
					}
					is_leaving = true;
					handler.submit(); // Wallee takes the whole window, then gives the buyer back
					leaving = session;
					setTimeout(() => {
						if (leaving === session) this.leave_provider_button();
					}, LEAVING_WAIT);
				},
				'pay',
			);
			if (!is_leaving) this.leave_provider_button();
			if (refusal?.exc_type === 'CheckoutPriceChangedError') {
				await this.refresh_with_the_cart();
			}
		},

		// The payment behind fields already drawn. Its method is named: by now the buyer may have picked another.
		open_payment_of(method, total) {
			return this.queue(async () => {
				await this.save_po_number();
				return this.start_payment({
					...this.payment_input(),
					payment_method: method,
					expected_total: total,
					draws_payment_form: true,
				});
			});
		},

		async pay_with_card_fields() {
			const { stripe, elements, ways } = card;
			const given = this.provider_fields;
			const method = this.payment_method;
			const total = this.total;
			this.step = 'payment';
			let is_leaving = false;
			let refusal = null;
			const leave_for = (address) => {
				is_leaving = true;
				globalThis.location.assign(address);
			};
			await save_change_and_leave(
				this,
				async () => {
					const shown = this.card_amount();
					elements.update(shown);
					// Read first, while the click still counts: a wallet opens its own window only from a click. What is missing is
					// said in the fields.
					const read = await elements.submit();
					if (read.error) {
						if (read.error.type === 'validation_error') return;
						throw new Error(read.error.message);
					}
					const session = await this.open_payment_of(method, total).catch(
						(error) => {
							refusal = error;
							throw error;
						},
					);
					if (session.action !== 'embed') {
						leave_for(session.redirect_url);
						return;
					}
					const { embed } = session;
					if (embed.ways.join() !== ways.join()) {
						// Stripe refuses a payment typed in fields that say otherwise. TWINT, which it takes no longer or takes again, is
						// not offered here once it has said no, even where the settings still name it.
						const is_refused =
							!embed.ways.includes('twint') &&
							this.card_ways(embed).includes('twint');
						given.twint = is_refused ? null : embed.twint;
						if (method === this.payment_method) {
							await this.prepare_card_fields([...embed.ways]);
						}
						throw new Error(this.$refs.payment_frame.dataset.unreadable);
					}
					// A currency Stripe counts otherwise than the browser: the server's amount is the payment's.
					if (embed.amount !== shown.amount) {
						elements.update({ amount: embed.amount });
						await elements.submit();
					}
					const answer = await stripe.confirmPayment({
						elements,
						clientSecret: embed.client_secret,
						confirmParams: {
							return_url: new URL(embed.confirmation_url, globalThis.location)
								.href,
							payment_method_data: { billing_details: embed.billing_details },
						},
						redirect: 'if_required',
					});
					const payment = answer.paymentIntent ?? answer.error?.payment_intent;
					if (['succeeded', 'processing'].includes(payment?.status)) {
						leave_for(embed.confirmation_url);
						return;
					}
					throw new Error(
						answer.error?.message ??
							this.$refs.payment_frame.dataset.unreadable,
					);
				},
				'pay',
			);
			if (!is_leaving) this.leave_provider_button();
			if (refusal?.exc_type === 'CheckoutPriceChangedError') {
				await this.refresh_with_the_cart();
			}
		},

		async prepare_provider_button() {
			this.card_fields_ready = false;
			if (this.provider_fields) return this.prepare_card_fields();
			const method = this.payment_method;
			const button = this.provider_button;
			this.provider_button_ready = provider_sessions.has(method);
			this.provider_button_loading = Boolean(
				button && !this.provider_button_ready,
			);
			if (!this.provider_button_loading) {
				return;
			}
			await this.load_provider_sessions(method, button);
			// The buyer may have picked another method meanwhile: its button is not this one's to change.
			if (method === this.payment_method) {
				this.provider_button_loading = false;
				this.provider_button_ready = provider_sessions.has(method);
			}
		},

		// A buyer without a PayPal account must read "or card" before choosing, and only PayPal knows if
		// it takes one here.
		offer_provider_cards() {
			for (const { id } of this.payment_methods) {
				const button =
					this.$refs.payment_frame && this.config.provider_buttons?.[id];
				if (button?.card && !provider_offers.has(id)) {
					provider_offers.add(id);
					this.load_provider_sessions(id, button);
				}
			}
		},

		// One load at a time for a method, whoever asks for it. A blocked script, a slow line: our own button stays, and
		// PayPal's own page takes the payment.
		load_provider_sessions(method, button) {
			if (provider_sessions.has(method)) {
				return Promise.resolve();
			}
			if (!provider_loads.has(method)) {
				const load = within(
					PROVIDER_WAIT,
					this.open_provider_sessions(method, button),
				)
					.then((sessions) => {
						provider_sessions.set(method, sessions);
						if (sessions.card) {
							this.provider_cards = [...this.provider_cards, method];
						}
					})
					.catch(() => {})
					.finally(() => provider_loads.delete(method));
				provider_loads.set(method, load);
			}
			return provider_loads.get(method);
		},

		// The next click then goes by PayPal's own page.
		drop_provider_button(method) {
			provider_sessions.delete(method);
			this.provider_cards = this.provider_cards.filter((id) => id !== method);
			this.provider_button_ready = provider_sessions.has(this.payment_method);
		},

		// `card` is the server's word that the shop may take a card through PayPal.
		async open_provider_sessions(
			method,
			{ client_id, script_url, locale, card },
		) {
			await load_payment_script(script_url);
			const sdk = await globalThis.paypal.createInstance({
				clientId: client_id,
				components: card
					? ['paypal-payments', 'paypal-guest-payments']
					: ['paypal-payments'],
				pageType: 'checkout',
				locale,
			});
			const offered = await sdk.findEligibleMethods({
				currencyCode: this.state?.currency,
			});
			if (!offered.isEligible('paypal')) {
				throw new Error('not eligible');
			}
			// A set for each of the two buttons.
			const callbacks = (by_card) => ({
				// The confirmation page takes the money, as it does for a buyer who comes back from PayPal's own page.
				onApprove: ({ orderId }) => {
					provider_approved = true;
					this.busy = 'pay';
					leaving_states.add(this);
					const payment =
						provider_payments.get(orderId) ??
						[...provider_payments.values()].at(-1);
					globalThis.location.assign(payment.embed.confirmation_url);
				},
				// Its window may end after the buyer chose another method: the page is then busy with that one.
				onCancel: () => {
					if (by_card) this.leave_provider_card();
					if (method === this.payment_method) this.leave_provider_button();
				},
				onError: () => {
					if (by_card) this.leave_provider_card(true);
					this.drop_provider_button(method);
					if (method === this.payment_method) {
						this.leave_provider_button();
						this.error =
							provider_refusal?.message ??
							this.$refs.payment_frame.dataset.unreadable;
					}
				},
			});
			// Without the card form, the button of PayPal's accounts stays.
			const account = sdk.createPayPalOneTimePaymentSession(callbacks(false));
			let card_form = null;
			if (card && offered.isEligible('card')) {
				try {
					card_form = await sdk.createPayPalGuestOneTimePaymentSession({
						...callbacks(true),
						onComplete() {}, // the SDK asks for one
					});
				} catch {}
			}
			return { account, card: card_form };
		},

		async pay_with_provider_button(session, by_card) {
			const method = this.payment_method;
			const total = this.total;
			this.step = 'payment';
			provider_refusal = null;
			provider_approved = false;
			let payment = null;
			let window_open = false;
			let shown = null; // The checkout the order was opened for
			await save_change_and_leave(
				this,
				async () => {
					// Not awaited before start(): the window must open on the click.
					const order = this.queue(async () => {
						try {
							await this.save_po_number();
							// Named here: by now the buyer may have picked another method, or PayPal's button
							// may be gone.
							payment = await this.start_payment({
								...this.payment_input(),
								payment_method: method,
								expected_total: total,
								draws_payment_form: true,
							});
							shown = this.state;
							const orderId = payment.embed.order_id;
							provider_payments.set(orderId, payment);
							return { orderId };
						} catch (error) {
							provider_refusal = error;
							throw error;
						}
					});
					try {
						// Settles once PayPal's window shows the order; the callbacks above say how it ends.
						const options = { presentationMode: 'auto' };
						// The card form is drawn beside its button, which the SDK does not find behind a form.
						if (by_card) options.targetElement = this.$refs.provider_card;
						await session.start(options, order);
						window_open = true;
					} catch {
						await order; // Our own server refused, and says why.
						// Or PayPal's window did not open: its own page takes the same order.
						this.drop_provider_button(method);
						// That page opens on the login of an account: for a card, the next click asks for the one
						// with a card form.
						if (by_card) {
							throw new Error(this.$refs.payment_frame.dataset.unreadable);
						}
						globalThis.location.assign(payment.redirect_url);
					}
				},
				'pay',
			);
			// PayPal covers the page while its window is open, so ours need not stay locked: a window closed before its
			// order came is never told to us. // Its card form is drawn in place of the other methods.
			if (window_open && !provider_approved) {
				if (by_card) {
					open_card = session;
					this.payment_form = { provider: 'paypal', mode: 'card' };
					// The checkout changed while the form was being drawn: it would charge the old total.
					if (this.state !== shown) this.close_payment_form();
				}
				this.leave_provider_button();
			}
			if (provider_refusal?.exc_type === 'CheckoutPriceChangedError') {
				await this.refresh_with_the_cart();
			}
		},

		// The server took a code off by itself: its tag is the cart's, and stayed under the words « We removed the code ».
		async refresh_with_the_cart() {
			await this.refresh();
			await this.read_the_cart();
		},

		async read_the_cart() {
			try {
				const { cart: store } = this.$store;
				const shown = store.cart;
				last_read += 1;
				const mine = last_read;
				const read = await commera.cart.get();
				// A change answered meanwhile, or a read asked after this one: its cart is the newer one.
				if (mine === last_read && store.cart === shown) store.cart = read;
			} catch {} // The page keeps what it shows.
		},

		// The cart changed in another tab: the totals come with the checkout, its lines stayed the old ones beside them. Its
		// articles are held against those it had, not against the cart (one given by a rule is not in it) but the first time.
		articles: null,
		async follow_the_cart() {
			if (!this.state) return;
			const { cart } = this.$store.cart;
			const shown = cart?.lines?.filter(({ selected }) => selected !== false);
			const before = this.articles ?? (shown && list_articles(shown));
			this.articles = list_articles(this.state.items ?? []);
			if (before !== undefined && before !== this.articles) {
				await this.read_the_cart();
			}
		},

		// The window was closed, or PayPal failed: the buyer is back on the checkout, free to try again.
		leave_provider_button() {
			leaving = null;
			this.busy = false;
			leaving_states.delete(this);
		},

		// The buyer closed PayPal's card form, or it failed and may still be there: the methods come back.
		leave_provider_card(failed = false) {
			if (!failed) open_card = null;
			if (this.payment_form?.mode === 'card') this.close_payment_form();
		},

		// The gateway's own form, drawn in the page.
		payment_form: null,
		// The TWINT dialog is open over the page.
		waiting_for_twint: false,
		// The provider's own page, framed in ours: its address, for the link that opens it whole.
		payment_page: null,

		async open_payment_form({ embed, redirect_url }) {
			// TWINT is a dialog over the checkout (components/twint_dialog.html); a page without
			// it keeps TWINT's own page.
			if (embed.provider === 'twint') {
				if (!document.querySelector('[data-twint-dialog]')) {
					globalThis.location.assign(redirect_url);
					return;
				}
				this.waiting_for_twint = true;
				this.$dispatch('commera:twint-open', embed);
				return;
			}
			// A page opened before the shop turned PayPal on has no button: PayPal's own page takes the order.
			if (embed.provider === 'paypal') {
				globalThis.location.assign(redirect_url);
				return;
			}
			// TWINT opens its app from Payrexx's page, never from a frame: a phone goes to the page itself. So does a shop
			// open on another address than the one the buyer is sent back to: the frame's could not be read.
			if (
				embed.mode === 'page' &&
				(globalThis.matchMedia('(pointer: coarse)').matches ||
					new URL(embed.returns_to).origin !== globalThis.location.origin)
			) {
				globalThis.location.assign(redirect_url);
				return;
			}
			this.payment_form = embed;
			if (embed.mode === 'page') {
				await this.$nextTick();
				this.draw_payment_page(redirect_url, embed.returns_to);
				return;
			}
			try {
				await load_payment_script(embed.script_url);
				this.open_lightbox();
			} catch {
				this.close_payment_form();
				// The gateway's own page takes the same transaction.
				globalThis.location.assign(redirect_url);
			}
		},

		// Payrexx's page in a frame, by Payrexx's own way to be framed (its gateway.min.js): told who frames it, it says its
		// height, the payment made and the click on its cross. Left untold, it would keep a buyer who paid on its « paid ».
		draw_payment_page(address, returns_to) {
			const frame = this.$refs.payment_frame;
			const { origin } = globalThis.location;
			const provider = new URL(address);
			provider.searchParams.set('appview', '1');
			const sheet = document.createElement('iframe');
			sheet.src = provider.href;
			sheet.title = frame.dataset.title;
			sheet.allow = 'payment';
			// Until it says its height; a bank's page never does, and scrolls in it.
			sheet.style.cssText =
				'display: block; width: 100%; height: clamp(35rem, 78vh, 56rem); border: 0';
			sheet.addEventListener('load', () => {
				let landed;
				try {
					landed = sheet.contentWindow.location.href;
				} catch {
					// Still at the provider, or at the bank: the browser gives this to the provider alone.
					sheet.contentWindow.postMessage(
						JSON.stringify({ origin, integrationMode: 'modal-gateway' }),
						provider.origin,
					);
					return;
				}
				// Back at the shop, paid or not: the whole window goes where the frame was sent.
				if (landed.startsWith(`${origin}/`)) globalThis.location.assign(landed);
			});
			paid_at = null;
			const listen = (event) => {
				if (
					event.source !== sheet.contentWindow ||
					event.origin !== provider.origin
				) {
					return;
				}
				const told = read_payrexx(event.data);
				if (told.transaction) {
					const status = String(told.transaction.status).toLowerCase();
					paid_at = NOT_PAID.has(status) ? null : returns_to;
				}
				if (told.height) {
					sheet.style.height = `${Number.parseInt(told.height, 10) + 10}px`;
				}
				if (told.closeModal !== undefined) this.close_payment_form();
			};
			page_listener?.abort();
			page_listener = new AbortController();
			const { signal } = page_listener;
			globalThis.addEventListener('message', listen, { signal });
			this.payment_page = address;
			frame.replaceChildren(sheet);
		},

		open_lightbox() {
			const failed = () => {
				this.error = this.$refs.payment_frame.dataset.unreadable;
			};
			globalThis.LightboxCheckoutHandler.startPayment(undefined, failed);
		},

		close_payment_form() {
			// Paid in Payrexx's page: whatever closes it, the buyer goes to the order. Where to is ours to say, not the frame's.
			if (paid_at) globalThis.location.assign(paid_at);
			paid_at = null;
			// PayPal's card form: closed from here, the SDK leaves its button greyed (tried on 22.12.2026).
			open_card?.cancel();
			open_card = null;
			this.$refs.provider_card?.removeAttribute('disabled');
			this.$refs.payment_frame.replaceChildren();
			// The height of the form just removed would stay as a blank.
			this.$refs.payment_frame.style.minHeight = '';
			this.payment_form = null;
			this.payment_page = null;
			page_listener?.abort();
		},

		// A payment made in the page, as pay() begins: PayPal's button, Stripe's fields. Nothing when the method is paid another way.
		pay_by_provider_button() {
			if (this.card_fields_ready) {
				return this.provider_fields.provider === 'wallee'
					? this.pay_with_wallee_fields()
					: this.pay_with_card_fields();
			}
			const sessions =
				this.provider_button && provider_sessions.get(this.payment_method);
			if (!sessions) return null;
			const by_card = this.provider_choice === 'card' && sessions.card;
			return this.pay_with_provider_button(
				by_card || sessions.account,
				Boolean(by_card),
			);
		},

		// An order collected in store, paid there: the button places it, it charges nothing.
		get is_paid_later() {
			return this.payment_methods.some(
				(method) => method.id === this.payment_method && method.is_paid_later,
			);
		},

		// A method with a surcharge has its own total (commera_b2b method_rules).
		get method_fee() {
			return this.summary?.method_fees?.[this.payment_method] ?? null;
		},
	};
});

// An invoice of the ERP paid from the account (commera/invoice_payments.py): the checkout's payment, its
// provider buttons and forms, on an invoice in place of a cart.
function invoice_payment({
	invoice,
	reference_id,
	provider_buttons,
	provider_fields,
}) {
	const payment = checkout({
		provider_buttons,
		provider_fields,
		saved_addresses: [],
		phone_countries: [],
	});
	const own = {
		invoice,
		reference_id,
		status: reference_id ? 'checking' : 'ready',
		not_completed: false,
		polls: 0,
		max_polls: 25,
		poll_timer: null,

		async init() {
			this.$watch('payment_method', () => this.prepare_provider_button());
			// An invoice whose amount changed: the form still open would charge the old one.
			this.$watch(
				'state',
				() => this.payment_form && this.close_payment_form(),
			);
			this.editing_address = false;
			this.ready = true;
			await this.$nextTick(); // the frame of the provider's form is read below
			this.show_invoice(invoice);
			if (reference_id) {
				await this.check();
			} else {
				this.show_what_is_left();
			}
		},

		show_invoice(described) {
			this.invoice = described;
			this.state = {
				currency: described.currency,
				summary: { total: described.due },
			};
			this.show_payment_methods(described.payment_methods);
		},

		show_what_is_left() {
			const { is_payable, is_unbooked, is_credited } = this.invoice;
			const held = is_unbooked ? 'unbooked' : is_credited ? 'credited' : '';
			this.status = held || (is_payable ? 'ready' : 'settled');
		},

		open_fields(method) {
			return commera.invoices.open_fields(this.invoice.name, method);
		},

		start_payment({ payment_method, expected_total, draws_payment_form }) {
			this.not_completed = false;
			return commera.invoices.start_payment({
				name: this.invoice.name,
				payment_method,
				expected_total,
				draws_payment_form,
			});
		},

		get cart_blocks_payment() {
			return false;
		},

		get total() {
			return this.invoice.due;
		},

		money(amount) {
			return commera.format.money(amount, this.invoice.currency);
		},

		signed_money(amount) {
			return commera.format.signed_money(amount, this.invoice.currency);
		},

		// Its message stays on the page: only the figures are read again.
		async refresh() {
			try {
				this.show_invoice(await commera.invoices.get(this.invoice.name));
				this.show_what_is_left();
			} catch (error) {
				this.error = error.message;
			}
		},

		async check() {
			const asked = this.reference_id;
			let result;
			try {
				result = await commera.invoices.get_payment(this.invoice.name, asked);
			} catch (error) {
				if (asked !== this.reference_id) return;
				// A server error or a lost connection says nothing about the payment, so it is asked again.
				if (error.status === 0 || error.status >= 500) {
					this.check_later();
					return;
				}
				this.show_what_is_left();
				return;
			}
			// The buyer chose another way meanwhile: only money that did arrive takes the page back.
			if (
				asked !== this.reference_id &&
				['pending', 'failed'].includes(result.status)
			) {
				return;
			}
			this.show_invoice(result.invoice);
			if (result.status === 'pending') {
				this.check_later();
			} else if (result.status === 'failed') {
				this.show_what_is_left();
				this.not_completed = this.status === 'ready';
			} else {
				this.status = result.status;
			}
		},

		check_later() {
			this.status = 'pending';
			this.polls += 1;
			globalThis.clearTimeout?.(this.poll_timer);
			if (this.is_still_polling) {
				this.poll_timer = setTimeout(() => this.check(), 3000);
			}
		},

		get is_still_polling() {
			return this.polls < this.max_polls;
		},

		async check_again() {
			this.polls = 0;
			await this.check();
		},

		// Another payment closes the one left open (release, in invoice_payments.py).
		pay_another_way() {
			globalThis.clearTimeout?.(this.poll_timer);
			this.polls = this.max_polls;
			this.reference_id = null;
			this.show_what_is_left();
		},
	};
	// Copied as they are written: a getter spread into an object would be read once.
	return Object.defineProperties(
		payment,
		Object.getOwnPropertyDescriptors(own),
	);
}

// What is often bought with the cart (commera/api/storefront/neo_cart_suggestions.py), asked only while
// the cart is on screen: in its window once open, at once on the cart page.
function neo_cart_suggestions() {
	return {
		products: [],
		asked: '',
		async read(cart) {
			if (this.$el.closest('[role="dialog"]') && !cart.open) return;
			const handles = [
				...new Set(
					(cart.cart?.lines ?? [])
						.map((line) => line.product?.handle)
						.filter(Boolean),
				),
			];
			const wanted = handles.join(' ');
			if (wanted === this.asked) return;
			this.asked = wanted;
			if (!handles.length) {
				this.products = [];
				return;
			}
			try {
				const products = await commera.search.get_cart_suggestions(handles, 4);
				if (this.asked === wanted) this.products = products ?? [];
			} catch {
				// A suggestion is never worth an error in the cart.
				this.products = [];
			}
		},
	};
}

// Read by name in the pages, as every function of a script is.
// The buyer's API access: the server draws each state, this acts and reloads the page.
// The secret of a key lives in `key`, in memory only: no storage, address or cookie, and leaving forgets it.
// `drawn` is the status of the access when the server drew the page.
function partner_api_access(drawn = '') {
	return {
		...form_state(),
		use_case: '',
		expected_volume: '',
		wants_to_send_orders: false,
		// What the buyer is asked to confirm first: '' (nothing), 'replace' or 'delete'.
		confirming: '',
		key: '',
		key_open: false,
		copied: false,
		stored: false,

		init() {
			globalThis.addEventListener('pagehide', () => this.forget_key());
			// A browser that brings the page back from its cache gets it drawn again, without the key.
			globalThis.addEventListener('pageshow', (event) => {
				if (event.persisted) location.reload();
			});
		},

		// Refused because the shop changed the access while the page was open: the page is drawn again and says it.
		async or_drawn_again(change) {
			try {
				await change();
			} catch (error) {
				const now = await commera.partner_api.get_access().catch(() => null);
				if (!now || (now.access?.status ?? '') === drawn) throw error;
				location.reload();
			}
		},

		async request_access() {
			const use_case = this.use_case.trim();
			if (!use_case) {
				this.error = commera.t('Say what you want to do with the API.');
				return;
			}
			// See or_drawn_again
			await save_change_and_leave(this, () =>
				this.or_drawn_again(async () => {
					await commera.partner_api.request_access({
						use_case,
						expected_volume: this.expected_volume.trim(),
						wants_to_send_orders: this.wants_to_send_orders,
					});
					location.reload();
				}),
			);
		},

		async create_key() {
			// See or_drawn_again
			await this.submit(() =>
				this.or_drawn_again(async () => {
					const made = await commera.partner_api.create_key();
					this.key = made.key;
					this.confirming = '';
					this.copied = false;
					this.stored = false;
					this.key_open = true;
				}),
			);
		},

		ask_to(what) {
			this.confirming = what;
			this.error = '';
		},

		cancel() {
			this.confirming = '';
		},

		// The old key stops at once: the buyer is asked first.
		async replace_key() {
			if (this.confirming === 'replace') await this.create_key();
		},

		async delete_key() {
			if (this.confirming !== 'delete') return;
			await save_change_and_leave(this, async () => {
				await commera.partner_api.delete_key();
				location.reload();
			});
		},

		async copy_key() {
			try {
				await globalThis.navigator.clipboard.writeText(this.key);
				this.copied = true;
			} catch {
				// No clipboard for this page: the key is selected, to copy by hand.
				this.copied = false;
				this.$refs.key?.select();
			}
		},

		forget_key() {
			this.key = '';
			this.key_open = false;
			this.copied = false;
			this.stored = false;
		},

		// The window closes only once the buyer says the key is kept somewhere safe.
		done() {
			if (!this.stored) return;
			this.forget_key();
			location.reload();
		},
	};
}

// A visitor asks for a business account (b2b/request.html): the Neoffice theme files the request for
// the shop's team and looks the company up in the commercial register. The answer is the same for every address.
function pro_account_request() {
	return {
		...form_state(),
		form: {
			company_name: '',
			tax_id: '',
			website: '',
			first_name: '',
			last_name: '',
			email: '',
			phone: '',
			address_line1: '',
			house_number: '',
			pincode: '',
			city: '',
			country: 'Switzerland',
			message: '',
		},
		suggestions: [],
		// The company the arrows walked to; -1 while the buyer types.
		active: -1,
		sender: null,
		sent: false,
		sent_to: '',

		// The form on the page: the guard of the shop's open forms (guest_form.js) joins its proof to the answers.
		open(form) {
			this.sender = commera.business_account.open(form);
		},

		get received_on() {
			const language = globalThis.document?.documentElement?.lang || undefined;
			return new Date().toLocaleDateString(language, {
				day: 'numeric',
				month: 'long',
			});
		},

		async search() {
			this.active = -1;
			const term = this.form.company_name.trim();
			if (term.length < 3) {
				this.suggestions = [];
				return;
			}
			try {
				const found = await commera.business_account.search_company(term);
				if (term === this.form.company_name.trim())
					this.suggestions = found ?? [];
			} catch {
				this.suggestions = [];
			}
		},

		// The arrows walk the list, round again at its ends.
		move_active(step) {
			const count = this.suggestions.length;
			if (!count) return;
			this.active =
				this.active < 0 && step < 0
					? count - 1
					: (this.active + step + count) % count;
			this.$refs.companies
				?.querySelectorAll('[role=option]')
				[this.active]?.scrollIntoView({
					block: 'nearest',
				});
		},

		// Enter picks the company walked to; without one it sends the form, as in every field.
		async pick_active(event) {
			const company = this.suggestions[this.active];
			if (!company) return;
			event.preventDefault();
			await this.pick(company);
		},

		// A pick sets the name and the identifier, then the registered address, street and number apart.
		async pick(company) {
			this.form.company_name = company.name || this.form.company_name;
			if (company.uid) this.form.tax_id = company.uid;
			this.suggestions = [];
			this.active = -1;
			try {
				const details = await commera.business_account.company_details(
					company.uid,
				);
				const address = {
					address_line1: details?.street,
					house_number: details?.house_number,
					pincode: details?.pincode,
					city: details?.city,
				};
				for (const [name, value] of Object.entries(address)) {
					if (value) this.form[name] = value;
				}
			} catch {
				// The applicant types the address.
			}
		},

		// A postcode that names one town fills the town, and never overwrites one that was typed.
		async fill_town() {
			const pincode = this.form.pincode.replace(/\D/g, '');
			if (pincode.length !== 4 || this.form.city.trim()) return;
			try {
				const towns = await commera.business_account.lookup_pincode(pincode);
				if (towns?.length === 1) this.form.city = towns[0].city;
			} catch {
				// The applicant types the town.
			}
		},

		async send() {
			if (this.sent) return;
			const required = [
				'company_name',
				'first_name',
				'last_name',
				'email',
				'address_line1',
				'house_number',
				'pincode',
				'city',
				'country',
			];
			if (required.some((name) => !String(this.form[name] ?? '').trim())) {
				this.error = commera.t('Fill in the fields marked with *.');
				return;
			}
			await this.submit(async () => {
				const fields = Object.fromEntries(
					Object.entries(this.form).map(([name, value]) => [
						name,
						String(value ?? '').trim(),
					]),
				);
				fields.email = fields.email.toLowerCase();
				// Sent with the proof of the page.
				await this.sender.send(fields);
				this.sent_to = fields.email;
				this.sent = true;
				// The button is at the foot of a long form: the thanks are read from their top.
				this.$nextTick(() => globalThis.scrollTo?.(0, 0));
			});
		},
	};
}
