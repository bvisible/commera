function product_url(product) {
	return commera.url(`/products/${encodeURIComponent(product.handle)}`);
}

function track_add_to_cart({ item_code, price, qty, currency }) {
	const unit_price = Number.parseFloat(price) || 0;
	const quantity = Number(qty) || 1;
	const line_value = unit_price * quantity;

	if (typeof globalThis.fbq === 'function') {
		globalThis.fbq('track', 'AddToCart', {
			content_ids: [item_code],
			content_type: 'product',
			value: line_value,
			currency: currency || globalThis.fb_currency,
		});
	}
	if (typeof globalThis.gtag === 'function') {
		globalThis.gtag('event', 'add_to_cart', {
			currency: currency || globalThis.ga4_currency,
			value: line_value,
			items: [{ item_id: item_code, price: unit_price, quantity }],
		});
	}
	if (typeof globalThis.lsAnalytics?.track === 'function') {
		globalThis.lsAnalytics.track('add_to_cart', {
			item_code,
			qty: quantity,
			value: line_value,
			currency: currency || globalThis.ls_currency,
		});
	}
}

// //// Neoffice — added function: this theme's checkout told nobody that a shopper had reached it, so the funnel read
// //// 0 at « Checkout » next to the orders placed. Once per page: `init` reads the checkout once. A shopper who arrives
// //// for the first time has no checkout before their address: their cart says what they come with.
async function track_begin_checkout(state) {
	const cart = state ? null : await commera.cart.get();
	const lines =
		state?.items ?? (cart?.lines ?? []).filter((line) => line.selected);
	if (!lines.length) return;
	const currency = (state ?? cart).currency;
	const value = Number.parseFloat(cart ? cart.total : state.summary?.total) || 0;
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

function track_purchase(order, details = null) {
	const order_name = order?.name;
	if (!order_name) return;
	const dedup_key = `fb_purchase_${order_name}`;
	try {
		if (globalThis.sessionStorage?.getItem(dedup_key)) return;
		globalThis.sessionStorage?.setItem(dedup_key, '1');
	} catch {
		// Private mode can block sessionStorage; still fire the event once.
	}

	const order_value =
		Number.parseFloat(
			details?.rounded_total ||
				details?.grand_total ||
				order.rounded_total ||
				order.grand_total ||
				0,
		) || 0;
	const currency = order.currency || details?.currency;

	// eventID lets Meta dedupe this browser hit against a server-side Purchase.
	if (typeof globalThis.fbq === 'function') {
		globalThis.fbq(
			'track',
			'Purchase',
			{ value: order_value, currency: currency || globalThis.fb_currency },
			{ eventID: order_name },
		);
	}
	if (typeof globalThis.gtag === 'function') {
		globalThis.gtag('event', 'purchase', {
			transaction_id: order_name,
			value: order_value,
			currency: currency || globalThis.ga4_currency,
		});
	}
}

async function save_change(state, change, action = true) {
	state.busy = action;
	state.error = '';
	try {
		await change();
	} catch (error) {
		state.error = error.message;
	} finally {
		state.busy = false;
	}
}

// A change that ends in a navigation keeps busy set, so its button stays off while the next page loads.
// A page restored from the back/forward cache comes back with it still set, so the restore clears it.
const leaving_states = new Set();

globalThis.addEventListener('pageshow', (event) => {
	if (!event.persisted) return;
	for (const state of leaving_states) state.busy = false;
	leaving_states.clear();
});

async function save_change_and_leave(state, change, action = true) {
	state.busy = action;
	state.error = '';
	leaving_states.add(state);
	try {
		await change();
	} catch (error) {
		state.error = error.message;
		state.busy = false;
		leaving_states.delete(state);
	}
}

//// Neoffice — a picture as a JPEG data URL of at most 1600 px (the photos of a return request).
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

// A Kenyan number as typed on a phone keypad: +254 708 374 149 becomes 0708374149.
function local_mpesa_phone(phone) {
	const digits = (phone ?? '').replace(/\D/g, '');
	if (digits.startsWith('254')) {
		return `0${digits.slice(3).replace(/^0/, '')}`;
	}
	return (phone ?? '').trim();
}

// Runs requests one after another, so the last reply to arrive is the server's latest state.
function request_queue() {
	let last = Promise.resolve();
	return (request) => {
		const reply = last.then(request, request);
		last = reply.catch(() => {});
		return reply;
	};
}

function typeahead() {
	return {
		query: '',
		results: null,
		// 'idle', 'loading', 'ready' (results answer the query, maybe with nothing) or 'failed'.
		status: 'idle',

		async search() {
			const query = this.query.trim();
			if (!query) {
				this.results = null;
				this.status = 'idle';
				return;
			}
			this.status = 'loading';
			let results;
			try {
				results = await commera.search.get_typeahead(query);
			} catch {
				if (query === this.query.trim()) {
					this.results = null;
					this.status = 'failed';
				}
				return;
			}
			if (query === this.query.trim()) {
				this.results = results;
				this.status = 'ready';
			}
		},

		// A method, not a getter: search_modal spreads typeahead(), which would freeze a getter's value.
		has_no_results() {
			return (
				this.status === 'ready' &&
				!this.results?.products.length &&
				!this.results?.categories.length
			);
		},

		product_url,

		money(product) {
			// A product the market does not sell has no price.
			return product.price === null
				? ''
				: commera.format.money(product.price, product.currency);
		},
	};
}

function form_state() {
	return {
		busy: false,
		error: '',
		saved: false,

		async submit(change, action) {
			this.saved = false;
			await save_change(this, change, action);
		},
	};
}

function get_option_values(variant) {
	return Object.fromEntries(
		(variant?.options ?? []).map((option) => [option.name, option.value]),
	);
}

function product_form(product) {
	const selected_variant = product.variants.find(
		(variant) => variant.id === product.variant_id,
	);
	return {
		...product,
		selected_options: get_option_values(selected_variant),
		qty: 1,
		image: 0,
		// Add to cart and the wishlist button are separate requests, so each has its own busy.
		busy: false,
		wishlist_busy: false,
		error: '',
		missing_option: false,
		saved: product.in_wishlist,
		add_button_passed: false,
		added: false,
		stock_limit_variant: null,
		// //// Neoffice — the stock the shopper picked, when two hold the size.
		chosen: null,
		// //// Neoffice — the gift card: the amount chosen on the page (commera_loyalty).
		gift_amount: product.gift_card?.start ?? null,
		gift_custom: !!product.gift_card && !product.gift_card.amounts.length,
		// //// Neoffice — a line that takes a choice which prices it, a course's duration (commera/line_choices.py).
		chosen_choice: product.line_choice?.start ?? null,

		init() {
			// The root starts under the sticky header and reaches far below the viewport,
			// so the button stops intersecting only once it is hidden above.
			const header_height = document.querySelector('header')?.offsetHeight ?? 0;
			// //// Neoffice — a product on request has no add button, so no buy bar to bring up either.
			this.$refs.add_button &&
				new IntersectionObserver(
					([entry]) => {
						this.add_button_passed = !entry.isIntersecting;
						document.body.classList.toggle(
							'has-buy-bar',
							this.add_button_passed,
						);
					},
					{ rootMargin: `-${header_height}px 0px 100000px 0px` },
				).observe(this.$refs.add_button);
			matchMedia('(width < 48rem)').addEventListener('change', (event) => {
				if (event.matches) this.$nextTick(() => this.scroll_rail_to_image());
			});
			const url = new URL(location.href);
			if (url.searchParams.has('save_to_wishlist')) {
				url.searchParams.delete('save_to_wishlist');
				history.replaceState(null, '', url);
				if (!product.is_guest && !this.saved) {
					this.toggle_wishlist();
				}
			}
		},

		get variant_options() {
			return commera.product.get_variant_options(product);
		},

		get variant() {
			return commera.product.select_variant(product, this.selected_options);
		},

		get_selected_name(option_index) {
			const option = this.variant_options[option_index];
			const selected_value = this.selected_options[option.name];
			return (
				option.values.find((value) => value.value === selected_value)?.name ??
				''
			);
		},

		is_selected(option_index, value_index) {
			const option = this.variant_options[option_index];
			return (
				this.selected_options[option.name] === option.values[value_index].value
			);
		},

		get_options_through(option_index, value_index) {
			const options = this.variant_options.slice(0, option_index + 1);
			return Object.fromEntries(
				options.map((option, index) => [
					option.name,
					index === option_index
						? option.values[value_index].value
						: this.selected_options[option.name],
				]),
			);
		},

		is_available(option_index, value_index) {
			const wanted = this.get_options_through(option_index, value_index);
			return product.variants.some(
				(variant) =>
					variant.available && commera.product.has_options(variant, wanted),
			);
		},

		select_option(option_index, value_index) {
			const wanted = this.get_options_through(option_index, value_index);
			const exact = commera.product.select_variant(product, {
				...this.selected_options,
				...wanted,
			});
			const variant = exact?.available
				? exact
				: product.variants.find(
						(variant) =>
							variant.available && commera.product.has_options(variant, wanted),
				  ) ?? exact;
			this.set_variant(variant);
		},

		set_variant(variant) {
			if (!variant) return;
			this.selected_options = get_option_values(variant);
			this.note_variant(variant); // //// Neoffice — see note_variant
		},

		//// Neoffice — upstream's writing of the address, on its own: the window of a card has none to write.
		note_variant(variant) {
			const url = new URL(location.href);
			url.searchParams.set('variant', variant.id);
			url.searchParams.delete('size');
			history.replaceState(history.state, '', url);
		},

		//// Neoffice — the stocks to choose between, and the one the next line is taken from.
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

		//// Neoffice — what the chosen stock holds, else what the size holds.
		get available_quantity() {
			return this.source
				? this.source.quantity_available
				: this.variant?.quantity_available;
		},

		get quantity_left() {
			if (product.as_request) return null; // //// Neoffice — a request asks for any quantity
			const available = this.available_quantity; // //// Neoffice — per stock
			if (available == null) return null;
			const in_cart = Alpine.store('cart').quantity_of(
				this.variant.id,
				this.source?.warehouse, // //// Neoffice
			);
			return Math.max(Math.floor(available) - in_cart, 0);
		},

		get at_stock_limit() {
			return this.stock_limit_variant === this.variant?.id;
		},

		add_one() {
			if (this.quantity_left !== null && this.qty >= this.quantity_left) {
				this.stock_limit_variant = this.variant.id;
				return;
			}
			this.qty++;
		},

		// //// Neoffice — the option of the line's choice that is picked, and the way to pick one.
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
			// //// Neoffice — a gift card costs the amount chosen.
			if (product.gift_card && this.gift_amount > 0) return this.gift_amount;
			// //// Neoffice — and a line with a choice costs the price of the option picked.
			if (this.chosen_option) return this.chosen_option.price;
			// A variant the market does not sell has a null price, never another variant's.
			return this.variant ? this.variant.price : product.price;
		},

		get compare_at_price() {
			const compare_at_price = this.variant?.compare_at_price;
			return compare_at_price > this.price ? compare_at_price : null;
		},

		get discount() {
			return Math.round((1 - this.price / this.compare_at_price) * 100);
		},

		money(amount) {
			return amount === null
				? ''
				: commera.format.money(amount, product.currency);
		},

		move_image(step, count) {
			this.image = (this.image + step + count) % count;
		},

		scroll_rail_to_image() {
			const gallery = this.$refs.gallery;
			const direction = getComputedStyle(gallery).direction === 'rtl' ? -1 : 1;
			gallery.scrollTo({
				left: direction * this.image * gallery.clientWidth,
				behavior: 'instant',
			});
		},

		sync_image_with_scroll() {
			const gallery = this.$refs.gallery;
			if (gallery.scrollWidth <= gallery.clientWidth) return;
			this.image = Math.round(
				Math.abs(gallery.scrollLeft) / gallery.clientWidth,
			);
		},

		save(change, action) {
			return save_change(this, change, action);
		},

		async add_to_cart() {
			// The button stays enabled while busy so it keeps focus, and the drawer can return focus to it.
			if (this.busy) return;
			this.missing_option = !this.variant;
			if (this.missing_option) {
				return;
			}
			if (this.quantity_left !== null && this.qty > this.quantity_left) {
				this.stock_limit_variant = this.variant.id;
				this.qty = Math.max(this.quantity_left, 1);
				if (!this.quantity_left) return;
			}
			await this.save(async () => {
				// //// Neoffice — the gift card line names its amount.
				const gift = product.gift_card && {
					attributes: { gift_card_amount: this.gift_amount ?? 0 },
				};
				// //// Neoffice — a line with a choice names the option picked.
				const chosen = product.line_choice && {
					attributes: {
						[product.line_choice.key]: this.chosen_choice,
					},
				};
				// //// Neoffice — and the line says which stock it comes from.
				const from_stock = this.source && {
					warehouse: this.source.warehouse,
				};
				await commera.cart.add_lines([
					// //// Neoffice — and that amount goes with the line.
					{
						item_code: this.variant.id,
						qty: this.qty,
						...gift,
						...chosen,
						...from_stock,
					},
				]);
				track_add_to_cart({
					item_code: this.variant.id,
					price: this.price,
					qty: this.qty,
					currency: product.currency,
				});
				this.added = true;
				setTimeout(() => {
					this.added = false;
				}, 1500);
				this.announce_added(); // //// Neoffice — see announce_added
			}, 'add_to_cart');
		},

		//// Neoffice — upstream opens the cart here; the window of a card closes instead (product_cards.js).
		announce_added() {
			globalThis.dispatchEvent(
				new CustomEvent('open-cart', { detail: { added: true } }),
			);
		},

		async toggle_wishlist() {
			if (product.is_guest) {
				const url = new URL(location.href);
				url.searchParams.set('save_to_wishlist', '1');
				this.$dispatch('open-auth', { redirect: url.pathname + url.search });
				return;
			}
			if (this.wishlist_busy) {
				return;
			}
			this.wishlist_busy = true;
			this.error = '';
			try {
				await (this.saved
					? commera.wishlist.remove(product.id)
					: commera.wishlist.add(product.id));
				this.saved = !this.saved;
			} catch (error) {
				this.error = error.message;
			} finally {
				this.wishlist_busy = false;
			}
		},
	};
}

//// Neoffice — the reviews of the product page: read, write one, change your own.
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

function accordion(section_id) {
	return {
		open: 'description',

		select(event) {
			if (event.detail.section !== section_id) {
				return;
			}
			const block = [
				...this.$root.querySelectorAll('[data-commera-block]'),
			].find((element) => element.dataset.commeraBlock === event.detail.id);
			if (block) {
				this.open = block.dataset.accordionKey;
			}
		},
	};
}

function listing_filters() {
	return {
		open: '',

		toggle(name) {
			this.open = this.open === name ? '' : name;
		},

		close() {
			if (!this.open) return;
			this.$el.querySelector(`[data-filter="${this.open}"]`).focus();
			this.open = '';
		},

		// //// Neoffice — the side column's boxes sit outside this form (form="listing-filters"), so its events
		// //// are listened to here; a box shown twice (pills and column) is told to its twin.
		init() {
			this.outside = (event) => {
				const field = event.target;
				// //// Neoffice — the lookup box of a long list of boxes: it hides, it never sends.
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

		// //// Neoffice — the boxes of the list whose words hold what was typed stay; a ticked box always stays.
		lookup(field) {
			const text = field.value.trim().toLocaleLowerCase();
			for (const row of field.parentElement.querySelectorAll('[data-facet-row]')) {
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

		apply() {
			const values = {};
			// //// Neoffice — the pills and the side column hold the same boxes: a value is sent once.
			const sent = {};
			for (const [key, value] of new FormData(this.$el)) {
				if (value === '' || sent[key]?.has(value)) continue;
				sent[key] = (sent[key] || new Set()).add(value);
				values[key] = values[key] ? `${values[key]},${value}` : value;
			}
			// //// Neoffice — a box the list ticks by itself says when the shopper unticks it.
			for (const box of this.$el.querySelectorAll(
				'input[data-unticked]:not(:checked)',
			)) {
				values[box.name] = box.dataset.unticked;
			}
			const query = new URLSearchParams(values).toString();
			globalThis.location.assign(
				query ? `${this.$el.action}?${query}` : this.$el.action,
			);
		},
	};
}

// //// Neoffice — infinite scroll: the next page of a list is added under this one as the shopper nears
// //// its end. The page links stay in the HTML for search engines, and come back if a load fails.
function listing_scroll() {
	return {
		busy: false,
		observer: null,
		// //// Neoffice — how many pages of the list are on screen.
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
			// //// Neoffice — the place is kept as it moves, for the way back and for a reload.
			this.$root.addEventListener('click', (event) => {
				if (event.target.closest('[data-product-grid] a')) this.remember();
			});
			// //// Neoffice — saved once the scrolling pauses.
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
			// //// Neoffice — not while the pages are being loaded back.
			if (this.restoring) return;
			history.scrollRestoration = this.loaded > 1 ? 'manual' : 'auto';
			const state = { listingPages: this.loaded, listingScroll: scrollY };
			history.replaceState({ ...history.state, ...state }, '');
		},

		async restore() {
			const { listingPages = 1, listingScroll = 0 } = history.state ?? {};
			// //// Neoffice — page one alone is left to the browser.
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
			// //// Neoffice — false: nothing was added.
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
				// //// Neoffice — one more page on screen.
				this.loaded += 1;
				this.busy = false;
				// Observed again, so that a short page that leaves the end in sight loads the next one.
				this.observer.disconnect();
				if (following.querySelector('a[rel="next"]')) {
					this.observer.observe(this.$refs.end);
				}
				// //// Neoffice — see restore().
				return true;
			} catch {
				this.busy = false;
				this.observer.disconnect();
				this.$root.querySelector('[data-pagination]').hidden = false;
				// //// Neoffice — see restore().
				return false;
			}
		},
	};
}

// //// Neoffice — upstream sends the code of a link from the page. Here the server puts it on the cart as it draws the
// page (referral_links.py): `refused` is the code it did not take, and why, as the code field says it.
const LINK_CODE_PARAMS = ['coupon', 'cc', 'discount'];

function order_summary(refused) {
	return {
		code: refused?.code ?? '', //// Neoffice
		busy: false,
		error: refused?.reason ?? '', //// Neoffice

		init() {
			// //// Neoffice — the checkout folds its summary on a phone: the reason would stay unread.
			if (refused && this.summary_open === false) this.summary_open = true;
			// //// Neoffice — every name of the code leaves the address, so a reload does not ask again.
			const url = new URL(globalThis.location.href);
			const named = LINK_CODE_PARAMS.filter((name) =>
				url.searchParams.has(name),
			);
			if (!named.length) return;
			for (const name of named) url.searchParams.delete(name);
			history.replaceState(history.state, '', url);
			// //// Neoffice — upstream sends the code from here.
		},

		get cart() {
			return this.$store.cart.cart;
		},

		get discount_codes() {
			// //// Neoffice — a gift card is typed as a code and has a row of its own, below.
			return this.all_codes.filter(
				(code_state) => !code_state.removed && code_state.kind !== 'gift_card',
			);
		},

		get removed_codes() {
			return this.all_codes.filter((code_state) => code_state.removed);
		},

		get all_codes() {
			return this.summary?.discount_codes ?? this.cart?.discount_codes ?? [];
		},

		get discounts() {
			const rows = this.summary?.discounts ?? this.cart?.discounts ?? [];
			// //// Neoffice — the points and the gift card have a row of their own above.
			return rows.filter(
				(row) =>
					row.kind !== 'points' &&
					(row.kind !== 'gift_card' || !this.gift_card),
			);
		},

		// //// Neoffice — the card that pays: what the cart says of it, with what it pays of this summary.
		get gift_card() {
			const is_card = (row) => row.kind === 'gift_card';
			const card = this.cart?.discount_codes?.find(is_card);
			if (!card) return null;
			const rows = this.summary?.discounts ?? this.cart?.discounts ?? [];
			const { amount, left } = rows.find(is_card) ?? {};
			return { ...card, amount, left };
		},

		// //// Neoffice — the shopper's loyalty points (commera_loyalty).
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
			await save_change(
				this,
				() => commera.cart.use_points(points),
				'points',
			);
		},

		get cart_taxes() {
			return this.summary ? [] : this.cart?.taxes ?? [];
		},

		get tax_summary() {
			const summary = this.summary
				? this.summary.tax_summary
				: this.cart?.tax_summary;
			// //// Neoffice — the VAT in the surcharge of the chosen method is in the price too.
			return this.method_fee
				? { ...summary, included: this.method_fee.included_tax }
				: summary;
		},

		get subtotal() {
			return (
				this.summary?.items_total ??
				this.cart?.items_total ??
				(this.cart?.discounts ?? []).reduce(
					(subtotal, discount) => subtotal + discount.amount,
					this.cart?.total ?? 0,
				)
			);
		},

		signed_money(amount) {
			return this.$store.cart.signed_money(amount);
		},

		money(amount) {
			return this.$store.cart.money(amount);
		},

		async apply_code() {
			const code = this.code.trim();
			await save_change(
				this,
				async () => {
					await commera.cart.apply_discount(code);
					this.code = '';
				},
				'apply',
			);
		},

		async remove_code(code) {
			await save_change(
				this,
				() => commera.cart.remove_discount(code),
				`remove:${code}`,
			);
		},
	};
}

function blank_address(country) {
	return {
		first_name: '',
		last_name: '',
		address_line1: '',
		address_line2: '',
		city: '',
		state: '',
		pincode: '',
		country: country ?? '',
		phone: '',
		// //// Neoffice — the house number of a Swiss address (localization/street.py), apart from the street.
		house_number: '',
	};
}

function address_form(address, country) {
	const form = blank_address(country);
	for (const key of Object.keys(form)) {
		form[key] = address[key] ?? form[key];
	}
	return form;
}

// //// Neoffice — a Swiss address is completed from the federal address register (GeoAdmin, no key). The request
// leaves the visitor's browser only once they type in the street of a Swiss address, and carries only that text.
const SWITZERLAND = 'Switzerland';
const GEOADMIN_SEARCH_URL =
	'https://api3.geo.admin.ch/rest/services/api/SearchServer';
const GEOADMIN_DELAY = 300;
const GEOADMIN_MIN_LENGTH = 3;

// //// Neoffice — the preferred address of a kind, when the shop names one the shopper still has.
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
		.replace(/[\u0300-\u036f]/g, '')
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

function blank_phone(country_code) {
	return {
		country: country_code ?? '',
		picked: false,
		open: false,
		query: '',
		active: 0,
	};
}

function flag(country_code) {
	return String.fromCodePoint(
		...(country_code ?? '')
			.toUpperCase()
			.split('')
			.map((character) => 127397 + character.charCodeAt()),
	);
}

// A form the shopper filled before switching markets, for the same page in the new market.
const MARKET_SWITCH_DRAFT = 'commera:market-switch-draft';

globalThis.addEventListener('commera:auth-changed', () => {
	try {
		globalThis.sessionStorage?.removeItem(MARKET_SWITCH_DRAFT);
	} catch {
		// Storage may be disabled by the browser.
	}
});

function save_market_draft(page, draft, destination, scope) {
	try {
		globalThis.sessionStorage.setItem(
			MARKET_SWITCH_DRAFT,
			JSON.stringify({
				page,
				draft,
				destination,
				scope,
				expires: Date.now() + 300000,
			}),
		);
	} catch {
		// Without storage the new market's page starts with a blank form.
	}
}

function take_market_draft(page, scope) {
	try {
		const saved = JSON.parse(
			globalThis.sessionStorage.getItem(MARKET_SWITCH_DRAFT),
		);
		globalThis.sessionStorage.removeItem(MARKET_SWITCH_DRAFT);
		return saved?.page === page &&
			saved.scope === scope &&
			saved.expires > Date.now() &&
			saved.destination ===
				`${globalThis.location.pathname}${globalThis.location.search ?? ''}`
			? saved.draft
			: null;
	} catch {
		return null;
	}
}

// Picking a country that another market sells to offers a switch to that market.
// `switches`: the market of each country name, and each market's URL and prompt.
function market_switch(switches) {
	return {
		switches: switches ?? { countries: {}, markets: {} },
		market_offer: null,

		// True when `country` is in another market: the shopper is asked first.
		offer_market(country, title, on_decline) {
			this.market_offer = null;
			const market = this.switches.markets[this.switches.countries[country]];
			if (!market) {
				return false;
			}
			this.market_offer = {
				prompt: market.prompt.replace('{0}', title || country),
				url: market.url,
				on_decline,
			};
			return true;
		},

		decline_market() {
			this.market_offer?.on_decline?.();
			this.market_offer = null;
		},

		switch_market(page, draft) {
			this.busy = 'market';
			leaving_states.add(this);
			save_market_draft(
				page,
				draft,
				this.market_offer.url,
				this.switches.draft_scope,
			);
			globalThis.location.assign(this.market_offer.url);
		},
	};
}

function country_code(config, country) {
	return config.phone_countries.find((option) => option.name === country)?.code;
}

function selected_title(event) {
	return event?.target?.selectedOptions?.[0]?.text?.trim();
}

// //// Neoffice — the gateways that draw their form in the page (commera_swiss_payments/actions.py).
const STRIPE_SCRIPT = 'https://js.stripe.com/v3/';
const payment_scripts = new Map();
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

function only_choice(choices) {
	return choices.length === 1 ? choices[0] : '';
}

// `wholesale`: whether this buyer may add a PO number here, and whether the store requires one.
function checkout(config, wholesale = {}) {
	// //// Neoffice — PayPal's sessions and the refusal of our own server, kept out of Alpine: its proxies break the SDK's objects.
	// //// A method has two: `account`, PayPal's window, and `card` where PayPal takes a card from a buyer without account.
	const provider_sessions = new Map();
	const provider_loads = new Map();
	const provider_offers = new Set();
	let open_card = null;
	const provider_payments = new Map();
	let provider_refusal = null;
	let provider_approved = false;
	return {
		...market_switch(config.market_switches),
		config,
		wholesale,
		po_no: '',
		// Once the buyer types, a refreshed checkout must not put the saved number back.
		po_edited: false,
		state: null,
		ready: false,
		sign_in_required: false,
		editing_address: true,
		email: config.email ?? '',
		last_captured_email: '',
		delivery_method: 'ship',
		pickup_location: only_choice(Object.keys(config.pickup_titles ?? {})),
		billing_same: true,
		// Business details print on the tax invoice; they never change a saved address.
		business: { enabled: false, name: '', tax_id: '' },
		// //// Neoffice — the shopper's preferred addresses first, else the first saved one.
		choices: {
			shipping: preferred_address(config, 'shipping'),
			billing: preferred_address(config, 'billing'),
		},
		forms: {
			shipping: blank_address(config.country),
			billing: blank_address(config.country),
			collector: { first_name: '', last_name: '', phone: '' }, // //// Neoffice — who comes for an order collected in store
		},
		phones: {
			shipping: blank_phone(country_code(config, config.country)),
			billing: blank_phone(country_code(config, config.country)),
			collector: blank_phone(country_code(config, config.country)), // //// Neoffice
		},
		address_formats: {},
		// //// Neoffice — the Swiss address form (localization/street.py) and its GeoAdmin suggestions.
		swiss: config.swiss ?? null,
		geo: { shipping: blank_geo(), billing: blank_geo() },
		shipping_options: [],
		shipping_reason: null,
		payment_methods: [],
		payment_method: '',
		// The number a method such as M-Pesa charges; it starts as the billing phone.
		payment_phone: '',
		summary_open: false,
		// The section the error belongs to; null once an action succeeds.
		step: null,
		busy: false,
		error: '',
		// The option the shopper just picked, while it saves; the radio shows it, then the server's.
		chosen_shipping_option: null,
		// Address, option, refresh and payment requests all rewrite state, so they run one at a time.
		queue: request_queue(),

		async init() {
			this.$watch('billing_same', () => this.offer_address_market());
			for (const kind of ['shipping', 'billing']) {
				this.$watch(`forms.${kind}.country`, (country) => {
					this.load_address_format(country);
					geo_close(this.geo[kind]); // //// Neoffice — suggestions are for a Swiss address only.
				});
			}
			this.load_address_format(this.forms.shipping.country);
			this.$watch('delivery_method', () => this.offer_address_market());
			// //// Neoffice — a checkout that changed has another total: the gateway's open form would charge the old one.
			this.$watch('state', () => this.payment_form && this.close_payment_form());
			this.$watch('payment_method', () => this.prefill_payment_phone());
			this.$watch('payment_method', () => this.prepare_provider_button()); // //// Neoffice
			globalThis.addEventListener('commera:cart-updated', () => this.refresh());
			globalThis.addEventListener('commera:checkout-updated', (event) =>
				this.show_state(event.detail),
			);
			try {
				this.state = await commera.checkout.refresh();
			} catch (error) {
				this.sign_in_required = error.status === 403;
				this.error = error.message;
			}
			if (this.state) {
				this.restore_state();
			}
			// //// Neoffice — see the function. A cart that cannot be read costs the figure, never the checkout.
			if (!this.sign_in_required) {
				track_begin_checkout(this.state).catch(() => {});
			}
			if (!this.restore_market_draft()) {
				this.apply_prefill();
			}
			this.prefill_collector(); // //// Neoffice
			if (!this.editing_address) {
				await this.load_options();
			}
			this.ready = true;
			if (!this.config.is_guest) {
				this.capture_email();
			}
		},

		async capture_email() {
			const email = (this.email || '').trim().toLowerCase();
			if (
				this.config.is_guest &&
				(!email || email === this.last_captured_email || !email.includes('@'))
			) {
				return;
			}
			if (!this.config.is_guest && this.last_captured_email) {
				return;
			}
			this.last_captured_email = email || '__signed_in__';
			try {
				await fetch(
					'/api/v2/method/commera.api.checkout.capture_checkout_email',
					{
						method: 'POST',
						headers: {
							'Content-Type': 'application/json',
							'X-Frappe-CSRF-Token': globalThis.frappe?.csrf_token ?? '',
						},
						body: JSON.stringify(this.config.is_guest ? { email } : {}),
					},
				);
			} catch {
				this.last_captured_email = '';
			}
		},

		// The form as the shopper left it in the market they switched from.
		restore_market_draft() {
			const draft = take_market_draft('checkout', this.switches.draft_scope);
			if (!draft) {
				return false;
			}
			Object.assign(this, {
				forms: { ...this.forms, ...draft.forms },
				choices: { ...this.choices, ...draft.choices },
				billing_same: draft.billing_same ?? this.billing_same,
				delivery_method: 'ship',
				editing_address: true,
			});
			if (this.config.is_guest && draft.email) {
				this.email = draft.email;
			}
			return true;
		},

		// //// Neoffice — the person already named on the cart, else whoever is signed in.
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

		apply_prefill() {
			const prefill = this.config.prefill;
			if (!prefill || !Object.keys(prefill).length) {
				return;
			}
			if (this.config.is_guest && prefill.email && !this.email) {
				this.email = prefill.email;
			}
			// Never overwrite an already-saved checkout address or a preselected saved address.
			if (
				this.state?.shipping_address ||
				this.state?.is_store_pickup ||
				this.choices.shipping !== 'new'
			) {
				return;
			}
			const fields = [
				'first_name',
				'last_name',
				'address_line1',
				'address_line2',
				'city',
				'state',
				'pincode',
			];
			for (const field of fields) {
				if (prefill[field] && !this.forms.shipping[field]) {
					this.forms.shipping[field] = prefill[field];
				}
			}
			if (prefill.country) {
				this.forms.shipping.country = prefill.country;
				this.follow_phone_country('shipping');
				this.load_address_format(prefill.country);
			}
		},

		choose_country(kind, event) {
			this.forms[kind].state = '';
			this.follow_phone_country(kind);
			this.offer_market(event.target.value, selected_title(event), () => {
				this.forms[kind].country = this.config.country ?? '';
				this.follow_phone_country(kind);
			});
		},

		address_format(kind) {
			return (
				this.address_formats[this.forms[kind].country] ??
				this.config.default_address_format
			);
		},

		// //// Neoffice — the Swiss address form of one address (street and number, NPA, canton, suggestions).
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

		async load_address_format(country) {
			if (!country || this.address_formats[country]) {
				return;
			}
			try {
				this.address_formats[country] =
					await commera.shop.get_address_format(country);
			} catch {
				this.address_formats[country] = this.config.default_address_format;
			}
		},

		follow_phone_country(kind) {
			const phone = this.phones[kind];
			if (!phone.picked) {
				phone.country =
					country_code(this.config, this.forms[kind].country) ?? phone.country;
			}
		},

		flag,

		phone_country(kind) {
			return this.config.phone_countries.find(
				(option) => option.code === this.phones[kind].country,
			);
		},

		phone_isd(kind) {
			return this.phone_country(kind)?.isd ?? '';
		},

		phone_options(kind) {
			const query = this.phones[kind].query.trim().toLowerCase();
			if (!query) {
				return this.config.phone_countries;
			}
			return this.config.phone_countries.filter(
				(option) =>
					option.title.toLowerCase().includes(query) ||
					option.name.toLowerCase().includes(query) ||
					option.isd.includes(query) ||
					option.code === query,
			);
		},

		toggle_phone_list(kind) {
			if (this.phones[kind].open) {
				this.close_phone_list(kind);
			} else {
				this.open_phone_list(kind);
			}
		},

		async open_phone_list(kind) {
			const phone = this.phones[kind];
			phone.open = true;
			phone.query = '';
			phone.active = Math.max(
				0,
				this.config.phone_countries.findIndex(
					(option) => option.code === phone.country,
				),
			);
			await this.$nextTick();
			this.$refs[`${kind}_phone_search`]?.focus();
			this.$refs[`${kind}_phone_list`]?.children[phone.active]?.scrollIntoView({
				block: 'nearest',
			});
		},

		close_phone_list(kind) {
			this.phones[kind].open = false;
		},

		async pick_phone_country(kind, option) {
			Object.assign(this.phones[kind], {
				country: option.code,
				picked: true,
				open: false,
			});
			await this.$nextTick();
			this.$refs[`${kind}_phone_input`]?.focus();
		},

		pick_active_phone_country(kind) {
			const option = this.phone_options(kind)[this.phones[kind].active];
			if (option) {
				this.pick_phone_country(kind, option);
			}
		},

		move_phone_active(kind, step) {
			const count = this.phone_options(kind).length;
			if (!count) {
				return;
			}
			const phone = this.phones[kind];
			phone.active = (phone.active + step + count) % count;
			this.$refs[`${kind}_phone_list`]?.children[phone.active]?.scrollIntoView({
				block: 'nearest',
			});
		},

		stored_phone(kind) {
			const typed = this.forms[kind].phone.trim();
			if (typed.startsWith('+')) {
				return typed;
			}
			const digits = typed.replace(/\D/g, '').replace(/^0+/, '');
			return digits ? `${this.phone_isd(kind)} ${digits}` : '';
		},

		restore_phone(kind, address) {
			const preferred = country_code(this.config, address.country);
			const match = /^(\+\d{1,4})\s+(.*)$/.exec(address.phone ?? '');
			const options = match
				? this.config.phone_countries.filter(
						(option) => option.isd === match[1],
				  )
				: [];
			const option =
				options.find((candidate) => candidate.code === preferred) ?? options[0];
			this.phones[kind] = {
				...blank_phone(option?.code ?? preferred),
				picked: Boolean(option) && option.code !== preferred,
			};
			if (option) {
				this.forms[kind].phone = match[2];
			}
		},

		// A saved address may be in another market too.
		offer_address_market() {
			this.market_offer = null;
			if (this.delivery_method !== 'ship') {
				return false;
			}
			const kinds = this.billing_same ? ['shipping'] : ['shipping', 'billing'];
			return kinds.some((kind) => {
				const choice = this.choices[kind];
				const country =
					choice === 'new'
						? this.forms[kind].country
						: this.config.saved_countries?.[choice];
				return this.offer_market(country, null, () => {
					this.choices[kind] = 'new';
					this.forms[kind].country = this.config.country ?? '';
					this.follow_phone_country(kind);
				});
			});
		},

		accept_market_switch() {
			if (!this.offer_address_market()) {
				return;
			}
			this.switch_market('checkout', {
				forms: this.forms,
				choices: this.choices,
				billing_same: this.billing_same,
				email: this.email,
			});
		},

		async show_state(state) {
			this.state = state;
			this.restore_state();
			if (!this.editing_address) {
				await this.load_options();
			}
		},

		restore_state() {
			const { state } = this;
			if (state.email && this.config.is_guest) {
				this.email = state.email;
			}
			if (!this.po_edited) {
				this.po_no = state.po_no ?? '';
			}
			// Set both ways: an agent can move a checkout from pickup back to delivery.
			this.delivery_method = state.is_store_pickup ? 'pickup' : 'ship';
			if (state.is_store_pickup) {
				this.pickup_location = state.store;
				// //// Neoffice — an agent may have named who comes for it
				if (state.collector) {
					this.forms.collector.first_name = '';
					this.prefill_collector();
				}
			} else if (state.shipping_address) {
				this.restore_address('shipping', state.shipping_address);
				this.billing_same =
					state.billing_address?.name === state.shipping_address.name;
				if (!this.billing_same && state.billing_address) {
					this.restore_address('billing', state.billing_address);
				}
			}
			this.editing_address = !(state.is_store_pickup || state.shipping_address);
			this.business = state.business
				? {
						enabled: true,
						name: state.business.name ?? '',
						tax_id: state.business.tax_id ?? '',
				  }
				: { enabled: false, name: '', tax_id: '' };
		},

		business_input() {
			const { enabled, name, tax_id } = this.business;
			return enabled
				? { name: name.trim(), tax_id: tax_id.trim().toUpperCase() }
				: null;
		},

		restore_address(kind, address) {
			if (this.config.saved_addresses.includes(address.name)) {
				this.choices[kind] = address.name;
				return;
			}
			this.choices[kind] = 'new';
			this.forms[kind] = address_form(address, this.config.country);
			this.restore_phone(kind, address);
		},

		// A background reload after the cart changed: it leaves busy to the shopper's own action.
		async refresh() {
			if (!this.state) {
				return;
			}
			try {
				await this.queue(async () => {
					this.state = await commera.checkout.refresh();
					if (!this.editing_address) {
						await this.load_options();
					}
				});
			} catch (error) {
				this.step = 'payment';
				this.error = error.message;
			}
		},

		// Until the checkout and the cart are both read; a failed or empty cart shows its own state.
		get is_loading() {
			const cart = this.$store.cart;
			if (this.sign_in_required || cart.status === 'failed') {
				return false;
			}
			return cart.status === 'loading' || (!this.ready && cart.count > 0);
		},

		get shown_shipping_option() {
			return this.chosen_shipping_option ?? this.state?.shipping_option;
		},

		async load_options() {
			const [shipping, payment_methods] = await Promise.all([
				this.state?.is_store_pickup
					? { options: [], reason: 'store_pickup' }
					: commera.checkout.list_shipping_options(),
				this.available_payment_methods(),
			]);
			this.shipping_options = shipping.options;
			this.shipping_reason = shipping.reason;
			this.show_payment_methods(payment_methods);
			await this.choose_only_shipping_option();
		},

		available_payment_methods() {
			return this.no_payment_due ? [] : commera.checkout.list_payment_methods();
		},

		show_payment_methods(payment_methods) {
			this.payment_methods = payment_methods;
			const ids = payment_methods.map((method) => method.id);
			if (!ids.includes(this.payment_method)) {
				this.payment_method = only_choice(ids);
			}
			this.offer_provider_cards(); // //// Neoffice
		},

		async choose_only_shipping_option() {
			const option_id = only_choice(
				this.shipping_options.map((option) => option.id),
			);
			if (!option_id || !this.needs_shipping_option) {
				return;
			}
			try {
				await this.save_shipping_option(option_id);
			} catch {}
		},

		async save_shipping_option(option_id) {
			this.state = await commera.checkout.set_shipping_option(option_id);
			this.show_payment_methods(await this.available_payment_methods());
		},

		address_input(kind) {
			if (this.choices[kind] !== 'new') {
				return this.choices[kind];
			}
			const { house_number, ...form } = this.forms[kind];
			// //// Neoffice — the checkout takes the street and its number as one line; the Address splits them again.
			if (this.swiss?.house_number && this.swiss_form(kind)) {
				form.address_line1 = join_street(form.address_line1, house_number);
			}
			return { ...form, phone: this.stored_phone(kind) };
		},

		async save_address() {
			this.step = 'address';
			this.market_offer = null;
			if (this.offer_address_market()) {
				return;
			}
			const email = this.config.is_guest ? this.email.trim() : undefined;
			await save_change(
				this,
				() =>
					this.queue(async () => {
						this.state =
							this.delivery_method === 'pickup'
								? await commera.checkout.set_store_pickup({
										warehouse: this.pickup_location,
										email,
										business: this.business_input(),
										// //// Neoffice — who comes for it
										collector: {
											first_name: this.forms.collector.first_name.trim(),
											last_name: this.forms.collector.last_name.trim(),
											phone: this.stored_phone('collector'),
										},
								  })
								: await commera.checkout.set_addresses({
										billing_address: this.address_input(
											this.billing_same ? 'shipping' : 'billing',
										),
										shipping_address: this.billing_same
											? undefined
											: this.address_input('shipping'),
										email,
										business: this.business_input(),
								  });
						await this.load_options();
						this.editing_address = false;
					}),
				'address',
			);
			if (!this.error) this.step = null;
		},

		async choose_shipping_option(option_id) {
			if (this.busy) {
				return;
			}
			this.step = 'shipping';
			this.chosen_shipping_option = option_id;
			await save_change(
				this,
				() =>
					this.queue(async () => {
						// //// Neoffice — the option is saved on the queue, as upstream does; the amounts then follow the cart.
						await this.save_shipping_option(option_id);
						// //// Neoffice — the cart may have been brought in again: the option amounts follow it.
						await this.load_options();
					}),
				`shipping:${option_id}`,
			);
			// Saved or refused, the radio now shows the option the server holds.
			this.chosen_shipping_option = null;
			if (!this.error) this.step = null;
		},

		async pay() {
			if (
				this.busy ||
				this.payment_form || // //// Neoffice — Enter in a field left on the page would open a second order.
				this.needs_shipping_option ||
				this.delivery_unavailable ||
				this.needs_payment_method
			) {
				return;
			}
			// //// Neoffice — PayPal's window opens over the page, on the click itself or the browser stops it.
			const sessions =
				this.provider_button && provider_sessions.get(this.payment_method);
			if (sessions) {
				const by_card = this.provider_choice === 'card' && sessions.card;
				return this.pay_with_provider_button(
					by_card || sessions.account,
					Boolean(by_card),
				);
			}
			const method = this.no_payment_due ? '' : this.payment_method;
			const total = this.total;
			this.step = 'payment';
			let price_changed = false;
			await save_change_and_leave(
				this,
				() =>
					this.queue(async () => {
						try {
							await this.save_po_number();
							// //// Neoffice — by the page's own method: an invoice starts its payment elsewhere than a cart.
							const session = await this.start_payment({
								...this.payment_input(), // //// Neoffice — PayPal's button sends the same
								payment_method: method,
								expected_total: total,
							});
							// //// Neoffice — Stripe and Wallee draw their form here.
							if (session.action === 'embed') {
								await this.open_payment_form(session);
								return;
							}
							globalThis.location.assign(session.redirect_url);
						} catch (error) {
							price_changed = error.exc_type === 'CheckoutPriceChangedError';
							throw error;
						}
					}),
				'pay',
			);
			// //// Neoffice — the buyer stays on the page to fill in the gateway's form.
			if (this.payment_form || this.waiting_for_twint) {
				this.busy = false;
				leaving_states.delete(this);
			}
			if (price_changed) {
				await this.refresh();
			}
		},

		// //// Neoffice — an invoice of the account opens its own payment (invoice_payment, below).
		start_payment(input) {
			return commera.checkout.start_payment(input);
		},

		// //// Neoffice — named apart from the form's own state: an invoice's payment has no cart to block it.
		get cart_blocks_payment() {
			return this.$store.cart.has_unavailable;
		},

		// //// Neoffice — what every way to pay sends, moved out of pay() for PayPal's button.
		payment_input() {
			return {
				payment_method: this.payment_method,
				expected_version: this.state.version,
				expected_total: this.total,
				// //// Neoffice — what the page said under the email address, kept on the order
				follow_up_notice: Boolean(this.config.follow_up_notice),
				// //// Neoffice — only a template with the frame can draw a form; and without PayPal's button, PayPal's own
				// //// page is asked for, the one that shows a card form.
				draws_payment_form:
					Boolean(this.$refs.payment_frame) &&
					!(
						this.provider_button && !provider_sessions.has(this.payment_method)
					),
				payment_phone: this.collects_phone
					? this.payment_phone.trim()
					: undefined,
			};
		},

		// //// Neoffice — a method paid by its provider's own button (PayPal, JavaScript SDK v6). The amount, the fee and
		// //// the rules stay the server's: the page only hands over the id of the order the server opened.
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
					!this.payment_form && // //// Neoffice
					!this.needs_shipping_option &&
					!this.delivery_unavailable &&
					!this.cart_blocks_payment, // //// Neoffice — see its definition
			);
		},

		// //// Neoffice — PayPal's second button, for a card alone.
		get shows_provider_card() {
			return (
				this.shows_provider_button &&
				this.provider_cards.includes(this.payment_method)
			);
		},

		async prepare_provider_button() {
			const method = this.payment_method;
			const button = this.provider_button;
			this.provider_button_ready = provider_sessions.has(method);
			this.provider_button_loading = Boolean(
				button && !this.provider_button_ready,
			);
			if (!this.provider_button_loading) {
				return;
			}
			await this.load_provider_sessions(method, button); // //// Neoffice
			// The buyer may have picked another method meanwhile: its button is not this one's to change.
			if (method === this.payment_method) {
				this.provider_button_loading = false;
				this.provider_button_ready = provider_sessions.has(method);
			}
		},

		// //// Neoffice — a buyer without a PayPal account must read "or card" before choosing, and only PayPal knows if
		// //// it takes one here.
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
				const load = Promise.race([
					this.open_provider_sessions(method, button),
					new Promise((_resolve, reject) =>
						setTimeout(() => reject(new Error('too slow')), PROVIDER_WAIT),
					),
				])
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

		// //// Neoffice — the next click then goes by PayPal's own page.
		drop_provider_button(method) {
			provider_sessions.delete(method);
			this.provider_cards = this.provider_cards.filter((id) => id !== method);
			this.provider_button_ready = provider_sessions.has(this.payment_method);
		},

		// //// Neoffice — `card` is the server's word that the shop may take a card through PayPal.
		async open_provider_sessions(
			method,
			{ client_id, script_url, locale, card },
		) {
			await load_payment_script(script_url);
			const sdk = await globalThis.paypal.createInstance({
				clientId: client_id,
				components: card // //// Neoffice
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
			// //// Neoffice — a set for each of the two buttons.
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
					if (by_card) this.leave_provider_card(); // //// Neoffice
					if (method === this.payment_method) this.leave_provider_button();
				},
				onError: () => {
					if (by_card) this.leave_provider_card(true); // //// Neoffice
					this.drop_provider_button(method);
					if (method === this.payment_method) {
						this.leave_provider_button();
						this.error =
							provider_refusal?.message ??
							this.$refs.payment_frame.dataset.unreadable;
					}
				},
			});
			// //// Neoffice — without the card form, the button of PayPal's accounts stays.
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

		async pay_with_provider_button(session, by_card) { // //// Neoffice
			const method = this.payment_method;
			const total = this.total;
			this.step = 'payment';
			provider_refusal = null;
			provider_approved = false;
			let payment = null;
			let window_open = false;
			let shown = null; // //// Neoffice — the checkout the order was opened for
			await save_change_and_leave(
				this,
				async () => {
					// Not awaited before start(): the window must open on the click.
					const order = this.queue(async () => {
						try {
							await this.save_po_number();
							// //// Neoffice — named here: by now the buyer may have picked another method, or PayPal's button
							// //// may be gone.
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
						// //// Neoffice — the card form is drawn beside its button, which the SDK does not find behind a form.
						if (by_card) options.targetElement = this.$refs.provider_card;
						await session.start(options, order);
						window_open = true;
					} catch {
						await order; // Our own server refused, and says why.
						// Or PayPal's window did not open: its own page takes the same order.
						this.drop_provider_button(method);
						// //// Neoffice — that page opens on the login of an account: for a card, the next click asks for the one
						// //// with a card form.
						if (by_card) {
							throw new Error(this.$refs.payment_frame.dataset.unreadable);
						}
						globalThis.location.assign(payment.redirect_url);
					}
				},
				'pay',
			);
			// PayPal covers the page while its window is open, so ours need not stay locked: a window closed before its
			// order came is never told to us. //// Neoffice — its card form is drawn in place of the other methods.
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
				await this.refresh();
			}
		},

		// The window was closed, or PayPal failed: the buyer is back on the checkout, free to try again.
		leave_provider_button() {
			this.busy = false;
			leaving_states.delete(this);
		},

		// //// Neoffice — the buyer closed PayPal's card form, or it failed and may still be there: the methods come back.
		leave_provider_card(failed = false) {
			if (!failed) open_card = null;
			if (this.payment_form?.mode === 'card') this.close_payment_form();
		},

		// //// Neoffice — the gateway's own form, drawn in the page.
		payment_form: null,
		// //// Neoffice — the TWINT dialog is open over the page.
		waiting_for_twint: false,
		payment_sending: false,
		wallee_method: null,

		async open_payment_form({ embed, redirect_url }) {
			// //// Neoffice — TWINT is a dialog over the checkout (components/twint_dialog.html); a page without
			// //// it keeps TWINT's own page.
			if (embed.provider === 'twint') {
				if (!document.querySelector('[data-twint-dialog]')) {
					globalThis.location.assign(redirect_url);
					return;
				}
				this.waiting_for_twint = true;
				this.$dispatch('commera:twint-open', embed);
				return;
			}
			// //// Neoffice — a page opened before the shop turned PayPal on has no button: PayPal's own page takes the order.
			if (embed.provider === 'paypal') {
				globalThis.location.assign(redirect_url);
				return;
			}
			const unreadable = this.$refs.payment_frame.dataset.unreadable;
			this.payment_form = embed;
			try {
				await load_payment_script(embed.script_url ?? STRIPE_SCRIPT);
				await this.$nextTick();
				await this.draw_payment_form(embed);
			} catch {
				this.close_payment_form();
				// Wallee's own page takes the same transaction; Stripe has none for an embedded form.
				if (embed.provider === 'wallee') {
					globalThis.location.assign(redirect_url);
					return;
				}
				throw new Error(unreadable);
			}
		},

		async draw_payment_form(embed) {
			if (embed.provider === 'stripe') {
				const stripe = globalThis.Stripe(embed.publishable_key);
				this.stripe_form = await stripe.initEmbeddedCheckout({
					clientSecret: embed.client_secret,
				});
				this.stripe_form.mount(this.$refs.payment_frame);
			} else if (embed.mode === 'lightbox') {
				this.open_lightbox();
			} else {
				this.draw_wallee_method(embed.methods[0].id);
			}
		},

		open_lightbox() {
			const failed = () => {
				this.error = this.$refs.payment_frame.dataset.unreadable;
			};
			globalThis.LightboxCheckoutHandler.startPayment(undefined, failed);
		},

		draw_wallee_method(id) {
			const frame = this.$refs.payment_frame;
			frame.replaceChildren();
			// //// Neoffice — the height of the form just removed would stay as a blank.
			frame.style.minHeight = '';
			this.wallee_method = id;
			this.payment_sending = false;
			const handler = globalThis.IframeCheckoutHandler(id);
			handler.setValidationCallback((result) => {
				if (result.success) {
					handler.submit();
					return;
				}
				this.payment_sending = false;
				this.error = (result.errors ?? [result.message]).filter(Boolean).join(' ');
			});
			handler.setHeightChangeCallback((height) => {
				frame.style.minHeight = `${height}px`;
			});
			handler.create(frame.id);
			this.wallee_handler = handler;
		},

		send_payment_form() {
			this.error = '';
			this.payment_sending = true;
			this.wallee_handler.validate();
		},

		close_payment_form() {
			// //// Neoffice — PayPal's card form: closed from here, the SDK leaves its button greyed (tried on 22.12.2026).
			open_card?.cancel();
			open_card = null;
			this.$refs.provider_card?.removeAttribute('disabled');
			this.stripe_form?.destroy();
			this.stripe_form = null;
			this.wallee_handler = null;
			this.$refs.payment_frame.replaceChildren();
			// //// Neoffice — the height of the form just removed would stay as a blank.
			this.$refs.payment_frame.style.minHeight = '';
			this.payment_form = null;
			this.payment_sending = false;
		},

		// Saved on the cart before payment starts, so the order carries it whichever method pays.
		async save_po_number() {
			if (!this.wholesale.po) {
				return;
			}
			const po_no = this.po_no.trim();
			if (this.wholesale.require_po && !po_no) {
				throw new Error(commera.t('Enter your PO number.'));
			}
			if (po_no === (this.state?.po_no ?? '')) {
				return;
			}
			const saved = await commera.wholesale.set_po_number(
				po_no,
				this.state.version,
			);
			this.state.po_no = saved.po_no;
			this.state.version = saved.version;
		},

		get no_payment_due() {
			return this.state?.summary?.total === 0;
		},

		get needs_payment_method() {
			return !this.no_payment_due && !this.payment_method;
		},

		// //// Neoffice — an order collected in store, paid there: the button places it, it charges nothing.
		get is_paid_in_store() {
			return this.payment_methods.some(
				(method) =>
					method.id === this.payment_method && method.is_paid_in_store,
			);
		},

		get is_cash_on_delivery() {
			if (this.no_payment_due) return false;
			return this.payment_methods.some(
				(method) =>
					method.id === this.payment_method && method.is_cash_on_delivery,
			);
		},

		get collects_phone() {
			if (this.no_payment_due) return false;
			return this.payment_methods.some(
				(method) => method.id === this.payment_method && method.collects_phone,
			);
		},

		get is_payment_phone_missing() {
			return this.collects_phone && !this.payment_phone.trim();
		},

		prefill_payment_phone() {
			if (!this.collects_phone || this.payment_phone) {
				return;
			}
			const address =
				this.state?.billing_address ?? this.state?.shipping_address;
			this.payment_phone = local_mpesa_phone(address?.phone);
		},

		get summary() {
			const summary = this.state?.summary;
			return this.is_cash_on_delivery ? summary?.cash_on_delivery : summary;
		},

		// //// Neoffice — a method with a surcharge has its own total (commera_b2b method_rules).
		get method_fee() {
			return this.summary?.method_fees?.[this.payment_method] ?? null;
		},

		get total() {
			const total =
				(this.method_fee?.total ??
					this.summary?.total ??
					this.$store.cart.cart?.total ??
					0) + (this.estimated_tax?.total ?? 0); // //// Neoffice — the method's own total first
			return this.shipping_pending
				? total - (this.summary?.shipping ?? 0)
				: total;
		},

		get estimated_tax() {
			const has_destination =
				this.state?.is_store_pickup ||
				this.state?.shipping_address ||
				this.state?.billing_address;
			return has_destination || this.summary?.tax_summary?.added
				? null
				: this.$store.cart.cart?.estimated_tax ?? null;
		},

		get shipping_amount() {
			return (this.summary?.shipping_discounts ?? []).reduce(
				(shipping, discount) => shipping + discount.amount,
				this.summary?.shipping ?? 0,
			);
		},

		get needs_shipping_option() {
			return (
				!this.state?.is_store_pickup &&
				this.shipping_options.length > 0 &&
				!this.state?.shipping_option
			);
		},

		get delivery_unavailable() {
			return (
				!this.state?.is_store_pickup && this.shipping_reason === 'unavailable'
			);
		},

		get shipping_pending() {
			return this.editing_address || this.needs_shipping_option;
		},

		get address_recap() {
			if (this.state?.is_store_pickup) {
				return this.config.pickup_titles[this.state.store] ?? this.state.store;
			}
			// //// Neoffice — the server writes it, as the address's country does: "1003 Lausanne" (localization/street.py).
			return (this.state?.shipping_address?.lines ?? []).join(', ');
		},

		signed_money(amount) {
			return this.$store.cart.signed_money(amount);
		},

		money(amount) {
			return this.$store.cart.money(amount);
		},
	};
}

function cart_link({ lines, is_merge, next_url, leave }) {
	return {
		status: lines.length ? 'adding' : 'done',
		error: '',

		async init() {
			if (!lines.length) return;
			if (!history.state?.cart_link_applied) {
				try {
					if (is_merge) {
						await commera.cart.add_lines(lines);
					} else {
						const cart = await commera.cart.get();
						await commera.cart.set_lines(lines, cart?.revision ?? null);
					}
				} catch (error) {
					this.error = error.message;
					this.status = 'failed';
					return;
				}
				history.replaceState({ ...history.state, cart_link_applied: true }, '');
			}
			this.status = 'done';
			if (leave) globalThis.location.replace(next_url);
		},
	};
}

function order_receipt(details) {
	if (!details?.payment_receipt) return null;
	return {
		receipt: details.payment_receipt,
		receipt_label: details.payment_receipt_label,
	};
}

function confirmation_status(result, details) {
	// //// Neoffice — money taken but no order placed (commera/unplaced_payments.py).
	if (result === 'Unplaced') return 'unplaced';
	const state = details?.payment_state;
	if (result === 'Refunded' || state === 'refunded') return 'refunded';
	if (result === 'Partially Refunded' || state === 'partially_refunded') {
		return 'partially_refunded';
	}
	if (result === 'Paid' || details?.is_paid) return 'paid';
	if (['Not Paid', 'Cancelled', 'Expired'].includes(result)) return 'failed';
	return 'unconfirmed';
}

function order_confirmation(config = {}) {
	return {
		status: config?.order
			? confirmation_status('Paid', config.details)
			: 'checking',
		error: '',
		had_network_error: false,
		reference_id: null,
		poll_timer: null,
		is_cash_on_delivery:
			new URLSearchParams(globalThis.location.search).get('payment_mode') ===
			'COD',
		order: config?.order ?? null,
		details: config?.details ?? null,
		gateway: null,
		payment: order_receipt(config?.details),
		polls: 0,
		max_polls: 25,
		// A new M-Pesa prompt from the failed page; busy is 'same_number' or 'new_number' while it sends.
		resend: { busy: false, error: '' },
		changing_number: false,
		new_phone: '',

		async init() {
			if (this.order) {
				return;
			}
			const params = new URLSearchParams(globalThis.location.search);
			const reference_id =
				params.get('reference_id') ??
				params.get('payment_id') ??
				params.get('session_id');
			if (!reference_id) {
				this.status = 'unconfirmed';
				return;
			}
			this.reference_id = reference_id;
			await this.check(reference_id);
		},

		get is_still_polling() {
			return this.status === 'pending' && this.polls < this.max_polls;
		},

		get could_not_check() {
			return (
				this.status === 'pending' &&
				!this.is_still_polling &&
				this.had_network_error
			);
		},

		get order_discounts() {
			return (this.details?.discounts ?? []).filter(
				(discount) => discount.discount_class === 'Order',
			);
		},

		get shipping_discounts() {
			return (this.details?.discounts ?? []).filter(
				(discount) => discount.discount_class === 'Shipping',
			);
		},

		get shipping_amount() {
			return this.shipping_discounts.reduce(
				(shipping, discount) => shipping + (Number(discount.amount) || 0),
				Number(this.details?.shipping) || 0,
			);
		},

		async check_again() {
			if (!this.reference_id) {
				return;
			}
			globalThis.clearTimeout?.(this.poll_timer);
			this.poll_timer = null;
			this.polls = 0;
			this.error = '';
			this.had_network_error = false;
			this.status = 'pending';
			await this.check(this.reference_id);
		},

		async check(reference_id) {
			let result;
			try {
				result = await commera.checkout.complete(reference_id);
			} catch (error) {
				// A server error or lost connection says nothing about the payment, so it is asked again.
				if (error.status === 0 || error.status >= 500) {
					this.had_network_error = true;
					this.poll_again(reference_id);
					return;
				}
				if (error.status === 403 || error.status === 404) {
					this.status = 'unconfirmed';
					return;
				}
				this.error = error.message;
				this.status = 'failed';
				return;
			}
			this.had_network_error = false;
			if (result.gateway) {
				this.gateway = result.gateway;
			}
			this.payment = result.payment ?? this.payment;
			if (result.status === 'Pending') {
				this.order = result.order;
				this.poll_again(reference_id);
				return;
			}
			const [cart, details] = await Promise.all([
				commera.cart.get().catch(() => null),
				result.order ? this.get_details(result.order) : null,
			]);
			if (cart) {
				Alpine.store('cart').cart = cart;
			}
			this.order = result.order;
			this.details = details;
			this.status = confirmation_status(result.status, details);
			if (this.is_refunded || this.status === 'paid') {
				this.payment = order_receipt(details) ?? this.payment;
			}
			if (result.status === 'Paid' && this.status === 'paid' && this.order) {
				track_purchase(this.order, this.details);
			}
		},

		get is_refunded() {
			return this.status === 'refunded' || this.status === 'partially_refunded';
		},

		get collects_phone() {
			return Boolean(this.payment?.collects_phone);
		},

		change_number() {
			this.changing_number = true;
			this.new_phone = this.new_phone || (this.payment?.phone ?? '');
			this.resend.error = '';
		},

		// A stale or expired review sends the shopper back to checkout.
		async send_new_prompt(payment_phone = this.payment?.phone) {
			if (this.status !== 'failed' || this.resend.busy) {
				return;
			}
			if (!this.payment?.reviewed_version) {
				globalThis.location.assign(commera.url('/cart/checkout'));
				return;
			}
			await save_change_and_leave(
				this.resend,
				async () => {
					try {
						const session = await commera.checkout.start_payment({
							payment_method: this.gateway,
							expected_version: this.payment.reviewed_version,
							expected_total: this.payment.amount,
							payment_phone: payment_phone?.trim(),
						});
						globalThis.location.assign(session.redirect_url);
					} catch (error) {
						if (error.exc_type !== 'CheckoutPriceChangedError') {
							throw error;
						}
						globalThis.location.assign(commera.url('/cart/checkout'));
					}
				},
				this.changing_number ? 'new_number' : 'same_number',
			);
		},

		poll_again(reference_id) {
			this.status = 'pending';
			this.polls += 1;
			globalThis.clearTimeout?.(this.poll_timer);
			if (this.polls < this.max_polls) {
				this.poll_timer = setTimeout(() => this.check(reference_id), 3000);
			}
		},

		get_details(order) {
			const key = new URL(
				order.link,
				globalThis.location.origin,
			).searchParams.get('key');
			return commera.account
				.get_order(order.name, key ?? undefined)
				.catch(() => null);
		},

		signed_money(amount) {
			return commera.format.signed_money(amount, this.currency);
		},

		money(amount) {
			return commera.format.money(amount, this.currency);
		},

		get currency() {
			return this.order?.currency ?? this.payment?.currency;
		},
	};
}

// //// Neoffice — an invoice of the ERP paid from the account (commera/invoice_payments.py): the checkout's payment, its
// //// provider buttons and forms, on an invoice in place of a cart.
function invoice_payment({ invoice, reference_id, provider_buttons }) {
	const payment = checkout({
		provider_buttons,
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
			this.$watch('state', () => this.payment_form && this.close_payment_form());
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

// //// Neoffice — what is often bought with the cart (commera/api/storefront/neo_cart_suggestions.py), asked only while
// //// the cart is on screen: in its window once open, at once on the cart page.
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

document.addEventListener('alpine:init', () => {
	Alpine.store('cart', {
		cart: null,
		// 'loading' until the cart is read, then 'ready', or 'failed' with a retry.
		status: 'loading',
		open: false,
		busy: false,
		error: '',
		stock_limit_line: null,

		get count() {
			return this.cart?.total_quantity ?? 0;
		},

		// A line the market has no price for: checkout refuses the cart until it is removed.
		get has_unavailable() {
			return (this.cart?.lines ?? []).some((line) => !this.can_order(line)); // //// Neoffice
		},

		//// Neoffice — in a cart that is a request, a line whose price is asked for is no line to remove.
		can_order(line) {
			return line.available !== false || Boolean(line.on_request);
		},

		//// Neoffice — what is missing for a free delivery, and how much of the way is done; null where none is promised.
		get free_delivery() {
			const above = this.cart?.free_delivery_above;
			if (above == null) return null;
			const missing = this.cart.free_delivery_shortfall;
			const share = above ? (100 * (above - missing)) / above : 100;
			return { missing, share: Math.min(Math.max(share, 0), 100) };
		},

		async init() {
			globalThis.addEventListener('commera:cart-updated', (event) => {
				this.cart = event.detail;
				this.status = 'ready';
			});
			//// Neoffice — a shop that sells nothing to this reader refuses the cart: asking put a 403 on every page.
			if (globalThis.document?.documentElement?.dataset?.cart === 'closed') {
				this.status = 'ready';
				return;
			}
			await this.load();
		},

		async load() {
			this.status = 'loading';
			try {
				this.cart = await commera.cart.get();
				this.status = 'ready';
			} catch (error) {
				this.error = error.message;
				this.status = 'failed';
			}
		},

		save(change, action) {
			return save_change(this, change, action);
		},

		//// Neoffice — of one stock when it is named.
		quantity_of(item_code, warehouse) {
			return (this.cart?.lines ?? [])
				.filter(
					(line) =>
						line.item_code === item_code &&
						(!warehouse || line.warehouse === warehouse),
				)
				.reduce((sum, line) => sum + line.qty, 0);
		},

		async add_one(line) {
			const available = line.quantity_available;
			if (
				available != null &&
				// //// Neoffice — each stock has its own limit
				this.quantity_of(line.item_code, line.warehouse) >=
					Math.floor(available)
			) {
				this.stock_limit_line = line.line_id;
				return;
			}
			await this.set_quantity(line, line.qty + 1);
		},

		async set_quantity(line, qty) {
			this.stock_limit_line = null;
			await this.save(
				() => commera.cart.update_lines([{ line_id: line.line_id, qty }]),
				`quantity:${line.line_id}`,
			);
		},

		async remove(line) {
			await this.save(
				() => commera.cart.remove_lines([line.line_id]),
				`remove:${line.line_id}`,
			);
		},

		async checkout() {
			await save_change_and_leave(
				this,
				() => commera.cart.go_to_checkout(),
				'checkout',
			);
		},

		signed_money(amount) {
			return commera.format.signed_money(amount, this.cart?.currency);
		},

		money(amount) {
			return commera.format.money(amount, this.cart?.currency);
		},

		product_url,
	});

	Alpine.data('typeahead', typeahead);
	Alpine.data('product_form', product_form);
	Alpine.data('listing_filters', listing_filters);
	// //// Neoffice — infinite scroll.
	Alpine.data('listing_scroll', listing_scroll);
	Alpine.data('accordion', accordion);
	Alpine.data('order_summary', order_summary);
	Alpine.data('checkout', checkout);
	Alpine.data('order_confirmation', order_confirmation);
	Alpine.data('invoice_payment', invoice_payment); // //// Neoffice — an invoice of the account
	Alpine.data('cart_link', cart_link);
	// //// Neoffice — bought together with the cart.
	Alpine.data('neo_cart_suggestions', neo_cart_suggestions);

	Alpine.data('search_modal', () => ({
		...typeahead(),
		open: false,

		show() {
			this.open = true;
			this.$nextTick(() => this.$refs.search_input.focus());
		},
	}));

	Alpine.data('wishlist', (count) => ({
		...form_state(),
		count,
		removed: [],

		async remove(product) {
			await this.submit(async () => {
				const wishlist = await commera.wishlist.remove(product);
				this.removed.push(product);
				this.count = wishlist.count;
			}, `remove:${product}`);
		},
	}));

	Alpine.data('wholesale_application', () => ({
		...form_state(),
		company_name: '',
		notes: '',
		submitted: false,

		async apply() {
			await this.submit(async () => {
				await commera.wholesale.apply({
					company_name: this.company_name.trim(),
					notes: this.notes.trim(),
				});
				this.submitted = true;
				this.$nextTick(() => this.$refs.done?.focus());
			});
		},
	}));

	//// Neoffice — the buyer's API access: the server draws each state, this acts and reloads the page.
	//// The secret of a key lives in `key`, in memory only: no storage, address or cookie, and leaving forgets it.
	//// Neoffice — `drawn` is the status of the access when the server drew the page.
	Alpine.data('partner_api_access', (drawn = '') => ({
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

		//// Neoffice — refused because the shop changed the access while the page was open: the page is drawn again and says it.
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
			//// Neoffice — see or_drawn_again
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
			//// Neoffice — see or_drawn_again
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
	}));

	//// Neoffice — a visitor asks for a business account (b2b/request.html): the Neoffice theme files the request for
	//// the shop's team and looks the company up in the commercial register. The answer is the same for every address.
	Alpine.data('pro_account_request', () => ({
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
		//// Neoffice — the company the arrows walked to; -1 while the buyer types.
		active: -1,
		sender: null,
		sent: false,
		sent_to: '',

		//// Neoffice — the form on the page: the guard of the shop's open forms (guest_form.js) joins its proof to the answers.
		open(form) {
			this.sender = commera.business_account.open(form);
		},

		get received_on() {
			const language = globalThis.document?.documentElement?.lang || undefined;
			return new Date().toLocaleDateString(language, { day: 'numeric', month: 'long' });
		},

		async search() {
			this.active = -1; //// Neoffice
			const term = this.form.company_name.trim();
			if (term.length < 3) {
				this.suggestions = [];
				return;
			}
			try {
				const found = await commera.business_account.search_company(term);
				if (term === this.form.company_name.trim()) this.suggestions = found ?? [];
			} catch {
				this.suggestions = [];
			}
		},

		//// Neoffice — the arrows walk the list, round again at its ends.
		move_active(step) {
			const count = this.suggestions.length;
			if (!count) return;
			this.active = this.active < 0 && step < 0 ? count - 1 : (this.active + step + count) % count;
			this.$refs.companies?.querySelectorAll('[role=option]')[this.active]?.scrollIntoView({
				block: 'nearest',
			});
		},

		//// Neoffice — Enter picks the company walked to; without one it sends the form, as in every field.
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
			this.active = -1; //// Neoffice
			try {
				const details = await commera.business_account.company_details(company.uid);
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
					Object.entries(this.form).map(([name, value]) => [name, String(value ?? '').trim()]),
				);
				fields.email = fields.email.toLowerCase();
				//// Neoffice — sent with the proof of the page.
				await this.sender.send(fields);
				this.sent_to = fields.email;
				this.sent = true;
				//// Neoffice — the button is at the foot of a long form: the thanks are read from their top.
				this.$nextTick(() => globalThis.scrollTo?.(0, 0));
			});
		},
	}));

	Alpine.data('cart_quote_request', (detail_url) => ({
		...form_state(),
		open: false,
		po_no: '',
		needed_by: '',
		buyer_note: '',

		toggle(event) {
			this.open = !this.open;
			this.error = '';
			const from_keyboard = !event || event.detail === 0;
			this.$nextTick(() => {
				if (this.open && from_keyboard) this.$refs.po?.focus();
				else if (!this.open && from_keyboard) this.$refs.trigger?.focus();
			});
		},

		close() {
			this.open = false;
			this.error = '';
			this.$nextTick(() => this.$refs.trigger?.focus());
		},

		async send() {
			await this.submit(async () => {
				const data = await commera.wholesale.request_quote({
					po_no: this.po_no.trim() || undefined,
					needed_by: this.needed_by || undefined,
					buyer_note: this.buyer_note.trim() || undefined,
				});
				window.location.href = `${detail_url}?id=${encodeURIComponent(
					data.name,
				)}`;
			});
		},
	}));

	// //// Neoffice — kept by name too: scripts/quotes.js builds the page of a quote on it
	globalThis.quote_review_pay = (config) => ({
		...form_state(),
		quote_name: config.quote_name,
		no_payment_due: Boolean(config.no_payment_due),
		payment_methods: config.payment_methods || [],
		payment_method:
			config.payment_methods?.length === 1 ? config.payment_methods[0].id : '',
		po_no: config.po_no || '',
		require_po: Boolean(config.require_po),
		payment_phone: '',
		addresses: config.addresses || [],
		selected_address: config.addresses?.[0]?.name || '',
		adding_address: Boolean(config.needs_address && !config.addresses?.length),
		form: { country: config.default_country || '' },
		needs_address: Boolean(config.needs_address),
		summary: config.summary || {},
		currency: config.currency,
		fallback_total: config.grand_total,
		field_error: '',
		show_decline: false,
		decline_reason: '',

		get address_pending() {
			return (
				this.needs_address && (this.adding_address || !this.selected_address)
			);
		},

		add_address() {
			this.clear_error();
			this.adding_address = true;
			this.$nextTick(() =>
				this.$refs.addressForm.querySelector('input')?.focus(),
			);
		},

		close_address() {
			this.clear_error();
			this.adding_address = false;
			this.$nextTick(() => this.$refs.addressPicker.focus());
		},

		async save_address() {
			if (this.busy) return;
			this.field_error = 'address';
			await this.submit(async () => {
				const saved = await commera.account.save_address(this.form);
				// //// Neoffice — as the server lists it: upstream left out the house number and wrote the country in English.
				const lines = saved.lines?.length
					? [saved.address_title, ...saved.lines]
					: [saved.address_line1, saved.city, saved.country];
				const label = lines.filter(Boolean).join(', ');
				this.addresses = [
					...this.addresses.filter((address) => address.name !== saved.name),
					{ name: saved.name, label },
				];
				this.selected_address = saved.name;
				this.form = { country: saved.country };
				this.close_address();
			}, 'address');
		},

		get selected_method() {
			return (
				this.payment_methods.find((m) => m.id === this.payment_method) || null
			);
		},

		get is_cod() {
			return Boolean(this.selected_method?.is_cod);
		},

		get collects_phone() {
			return Boolean(this.selected_method?.collects_phone);
		},

		get payable_total() {
			if (this.is_cod && this.summary?.cash_on_delivery) {
				return this.summary.cash_on_delivery.total ?? this.summary.total;
			}
			// //// Neoffice — a method with a surcharge has its own total (commera_b2b method_rules)
			const fee = this.summary?.method_fees?.[this.payment_method];
			return fee?.total ?? this.summary?.total ?? this.fallback_total;
		},

		money(amount) {
			const value = amount ?? this.fallback_total;
			return commera.format?.money
				? commera.format.money(value, this.currency)
				: `${this.currency} ${Number(value || 0).toFixed(2)}`;
		},

		clear_error(field = '') {
			if (!field || this.field_error === field) {
				this.error = '';
				this.field_error = '';
			}
		},

		toggle_decline() {
			this.show_decline = !this.show_decline;
			this.clear_error();
			this.$nextTick(() => {
				if (this.show_decline) {
					(this.$refs.declineReason || this.$refs.declineConfirm)?.focus();
				} else {
					this.$refs.declineTrigger?.focus();
				}
			});
		},

		close_decline() {
			this.show_decline = false;
			this.clear_error();
			this.$nextTick(() => this.$refs.declineTrigger?.focus());
		},

		async pay() {
			if (this.busy || this.address_pending) return;
			this.clear_error();
			if (!this.no_payment_due && !this.payment_method) {
				this.field_error = 'payment';
				this.error = commera.t('Choose a payment method to continue.');
				this.$nextTick(() =>
					this.$refs.paymentMethods?.querySelector('input')?.focus(),
				);
				return;
			}
			if (this.collects_phone && !this.payment_phone.trim()) {
				this.field_error = 'phone';
				this.error = commera.t('Enter your M-Pesa phone number to continue.');
				this.$nextTick(() => this.$refs.paymentPhone?.focus());
				return;
			}
			if (this.require_po && !this.po_no.trim()) {
				this.field_error = 'po';
				this.error = commera.t(
					'Enter a purchase order number before placing your order.',
				);
				this.$nextTick(() => this.$refs.poInput?.focus());
				return;
			}
			await this.submit(async () => {
				const data = await commera.wholesale.start_quote_payment({
					quote_name: this.quote_name,
					key: config.key, // //// Neoffice — the link of its e-mail opened it
					payment_mode: this.payment_method,
					po_no: this.po_no.trim(),
					expected_total: this.payable_total,
					payment_phone: this.collects_phone
						? this.payment_phone.trim()
						: undefined,
					billing_address:
						this.needs_address && !config.has_billing
							? this.selected_address
							: undefined,
					shipping_address:
						this.needs_address && !config.has_shipping
							? this.selected_address
							: undefined,
				});
				window.location.href = data.order_url;
			}, 'pay');
		},

		async decline() {
			await this.submit(async () => {
				await commera.wholesale.decline_quote({
					quote_name: this.quote_name,
					key: config.key, // //// Neoffice
					reason: this.decline_reason.trim() || undefined,
				});
				window.location.reload();
			}, 'decline');
		},
	});
	Alpine.data('quote_review_pay', globalThis.quote_review_pay); // //// Neoffice — see above

	Alpine.data('profile_form', (profile) => ({
		...form_state(),
		profile,

		async save() {
			await this.submit(async () => {
				this.profile = await commera.account.update_profile(this.profile);
				this.saved = true;
			});
		},
	}));

	// `default_country`: a secondary market's country for a new address.
	Alpine.data('address_book', (addresses, switches, default_country) => ({
		...form_state(),
		...market_switch(switches),
		addresses,
		default_country: default_country ?? '',
		form: null,
		// //// Neoffice — the Swiss address form (localization/street.py): set by the page's x-init.
		swiss: null,
		geo: blank_geo(),
		// //// Neoffice — the address a "Delete" button is asking about.
		confirm_remove: null,

		init() {
			this.form = take_market_draft('address_book', this.switches.draft_scope);
		},

		edit(address = {}) {
			this.error = '';
			this.market_offer = null;
			geo_close(this.geo); // //// Neoffice — a Swiss address's suggestions belong to one form.
			this.confirm_remove = null; // //// Neoffice — a question left open is over.
			this.form = { country: this.default_country, ...address };
			// //// Neoffice — a Swiss address names its canton from the list, and has a number field to fill.
			if (this.swiss) {
				this.form.state = canton_name(this.swiss, this.form.state);
				if (this.swiss.house_number) {
					this.form.house_number ??= '';
				}
			}
		},

		close() {
			this.error = '';
			this.market_offer = null;
			this.form = null;
			geo_close(this.geo); // //// Neoffice — see edit().
		},

		choose_country(event) {
			geo_close(this.geo); // //// Neoffice — see edit().
			this.offer_market(event.target.value, selected_title(event), () => {
				this.form.country = this.default_country;
			});
		},

		// //// Neoffice — the Swiss address form: its test and its GeoAdmin suggestions.
		get swiss_form() {
			return Boolean(this.swiss) && this.form?.country === SWITZERLAND;
		},

		geo_input() {
			geo_input(this.geo, this.swiss, this.form);
		},

		geo_enter(event) {
			geo_enter(this.geo, this.swiss, this.form, event);
		},

		geo_move(step) {
			geo_move(this.geo, step);
		},

		geo_pick(item) {
			geo_pick(this.geo, this.swiss, this.form, item);
		},

		geo_close() {
			geo_close(this.geo);
		},

		accept_market_switch() {
			this.switch_market('address_book', this.form);
		},

		async save() {
			await this.submit(async () => {
				await commera.account.save_address(this.form);
				this.addresses = await commera.account.list_addresses();
				this.form = null;
			});
		},

		// //// Neoffice — "Delete" asks first; "Yes, delete" is the call to remove().
		ask_remove(address) {
			this.confirm_remove = address.name;
		},

		cancel_remove() {
			this.confirm_remove = null;
		},

		async remove(address) {
			this.confirm_remove = null; // //// Neoffice — see ask_remove().
			await this.submit(async () => {
				await commera.account.delete_address(address.name);
				this.addresses = this.addresses.filter(
					(entry) => entry.name !== address.name,
				);
			}, `remove:${address.name}`);
		},
	}));

	Alpine.data('auth_form', ({ mode, redirect }) => ({
		...form_state(),
		mode,
		redirect,
		step: 'details',
		first_name: '',
		last_name: '',
		email: '',
		code: '',
		resent: false,
		// Seconds until another code may be asked for; it starts when a code is sent.
		resend_wait: 0,
		resend_timer: null,

		start_resend_wait() {
			clearInterval(this.resend_timer);
			this.resend_wait = 15;
			this.resend_timer = setInterval(() => {
				this.resend_wait -= 1;
				if (this.resend_wait <= 0) clearInterval(this.resend_timer);
			}, 1000);
		},

		switch_mode(next_mode) {
			this.mode = next_mode;
			this.step = 'details';
			this.code = '';
			this.error = '';
		},

		async request_code() {
			if (this.mode === 'login') {
				await commera.auth.send_login_code(this.email);
			} else {
				await commera.auth.send_signup_code({
					email: this.email,
					first_name: this.first_name,
					last_name: this.last_name,
				});
			}
		},

		async send_code() {
			await this.submit(async () => {
				await this.request_code();
				this.resent = false;
				this.code = '';
				this.step = 'code';
				this.start_resend_wait();
			}, 'send');
		},

		async resend_code() {
			if (this.resend_wait > 0) {
				return;
			}
			await this.submit(async () => {
				await this.request_code();
				this.resent = true;
				this.code = '';
				this.start_resend_wait();
			}, 'resend');
		},

		async verify() {
			this.resent = false;
			await save_change_and_leave(
				this,
				async () => {
					if (this.mode === 'login') {
						await commera.auth.log_in({ email: this.email, code: this.code });
					} else {
						await commera.auth.sign_up({
							email: this.email,
							first_name: this.first_name,
							last_name: this.last_name,
							code: this.code,
						});
					}
					if (this.redirect) {
						location.assign(this.redirect);
					} else {
						location.reload();
					}
				},
				'verify',
			);
		},
	}));

	Alpine.data('log_out_button', () => ({
		busy: false,
		error: '',

		async log_out() {
			await save_change_and_leave(this, async () => {
				await commera.auth.log_out();
				location.assign(commera.url('/'));
			});
		},
	}));

	Alpine.data(
		'order_detail',
		({
			name,
			currency = '',
			returnable_items = [],
			reasons = [],
			pending_items = [],
			returned_items = [],
			buy_again = null, // //// Neoffice — { lines, left_out }: buy_again.py
		}) => ({
			...form_state(),
			returnable_items,
			reasons_list: reasons,
			pending_items,
			returned_items,
			confirm_cancel: false,
			show_return: false,
			selected: [],
			reasons: {},
			return_qtys: {},
			//// Neoffice — one word and photos for the whole request, in place of upstream's comment per item.
			word: '',
			photos: [],
			missing_reasons: false,
			left_out: '',
			copied_key: null,
			live_announcement: '',
			_copy_timer: null,

			init() {
				for (const item of this.returnable_items) {
					this.return_qtys[item.item_code] = item.max_qty;
				}
				//// Neoffice — a single item to return is the one meant.
				if (this.returnable_items.length === 1) {
					this.selected = [this.returnable_items[0].item_code];
				}
			},

			announce(message) {
				this.live_announcement = '';
				this.$nextTick(() => {
					this.live_announcement = message;
				});
			},

			toggle_return() {
				this.show_return = !this.show_return;
				this.confirm_cancel = false;
				this.error = ''; // //// Neoffice — the drawer opens clean
			},

			close_return() {
				this.show_return = false;
				this.$nextTick(() => this.$refs.returnTrigger?.focus());
			},

			toggle_cancel() {
				this.confirm_cancel = !this.confirm_cancel;
				this.show_return = false;
			},

			close_cancel() {
				this.confirm_cancel = false;
				this.$nextTick(() => this.$refs.cancelTrigger?.focus());
			},

			step_return_qty(code, delta, max_qty) {
				const current = Number(this.return_qtys[code] || max_qty);
				const next = Math.min(Math.max(current + delta, 1), max_qty);
				this.return_qtys[code] = next;
			},

			format_money(amount) {
				return commera.format?.money
					? commera.format.money(amount, currency)
					: `${currency} ${Number(amount || 0).toFixed(2)}`;
			},

			//// Neoffice — a photo is drawn again in the browser: it leaves as a JPEG of at most 1600 px, so a phone's
			//// Neoffice — picture goes through on a slow line, and without the place it was taken at.
			async add_photos(event) {
				const files = [...event.target.files].slice(0, 4 - this.photos.length);
				event.target.value = '';
				this.error = '';
				for (const file of files) {
					try {
						this.photos.push(await shrink_photo(file));
					} catch {
						this.error = event.target.dataset.unreadable;
					}
				}
			},

			//// Neoffice — « Buy again »: what the shop still sells of the order goes to the cart, which opens.
			async buy_again() {
				await this.submit(async () => {
					await commera.cart.add_lines(buy_again.lines);
					this.left_out = buy_again.left_out.join(', ');
					globalThis.dispatchEvent(
						new CustomEvent('open-cart', { detail: { added: true } }),
					);
				}, 'buy_again');
			},

			async copy_text(key, value, label = 'Copied') {
				const text = String(value ?? '');
				let copied = false;
				if (navigator.clipboard?.writeText) {
					try {
						await navigator.clipboard.writeText(text);
						copied = true;
					} catch {
						copied = false;
					}
				}
				if (!copied && document.execCommand) {
					const input = document.createElement('textarea');
					input.value = text;
					input.setAttribute('readonly', '');
					input.style.position = 'fixed';
					input.style.opacity = '0';
					document.body.appendChild(input);
					input.select();
					try {
						copied = document.execCommand('copy');
					} catch {
						copied = false;
					}
					input.remove();
				}
				if (!copied) {
					this.announce('Could not copy automatically');
					return;
				}
				this.copied_key = key;
				this.announce(label);
				clearTimeout(this._copy_timer);
				this._copy_timer = setTimeout(() => {
					if (this.copied_key === key) this.copied_key = null;
				}, 2000);
			},

			async cancel() {
				await save_change_and_leave(this, async () => {
					await commera.orders.cancel(name);
					location.reload();
				});
			},

			//// Neoffice — the page is read again: it shows the request and its steps (returns_view.py).
			async request_return() {
				this.missing_reasons =
					this.reasons_list.length > 0 &&
					this.selected.some((item_code) => !this.reasons[item_code]);
				if (this.missing_reasons || !this.selected.length) return;
				await save_change_and_leave(this, async () => {
					//// Neoffice — one word and the photos go with the items
					await commera.orders.request_return(
						name,
						this.selected.map((item_code) => ({
							item_code,
							qty: this.return_qtys[item_code],
							reason: this.reasons[item_code],
						})),
						{ word: this.word.trim(), photos: [...this.photos] }, //// Neoffice
					);
					location.reload();
				});
			},

			//// Neoffice — added
			async cancel_return(request) {
				await save_change_and_leave(
					this,
					async () => {
						await commera.orders.cancel_return_request(name, request);
						location.reload();
					},
					request,
				);
			},
		}),
	);

	Alpine.data('track_order', () => ({
		...form_state(),
		order_number: '',
		email: '',
		message: '',

		async send() {
			await this.submit(async () => {
				this.message = await commera.orders.send_order_link({
					order_number: this.order_number,
					email: this.email,
				});
			});
		},
	}));

	Alpine.data('newsletter', () => ({
		email: '',
		busy: false,
		error: '',
		subscribed: false,

		async subscribe() {
			if (this.busy) return;
			await save_change(this, async () => {
				await commera.shop.subscribe_to_newsletter(this.email);
				this.subscribed = true;
			});
		},
	}));

	Alpine.data('hero', (slide_count) => ({
		slide: 0,
		selected: false,
		hovered: false,
		focused: false,
		offscreen: false,
		autoplay: false,

		get paused() {
			return this.hovered || this.focused || this.offscreen;
		},

		init() {
			this.$el.addEventListener('commera:block:select', (event) => {
				const slides = [...this.$el.querySelectorAll('[data-commera-block]')];
				const index = slides.indexOf(event.target);
				if (index === -1) return;
				this.slide = index;
				this.selected = true;
			});
			this.$el.addEventListener('commera:block:deselect', () => {
				this.selected = false;
			});
			if (
				slide_count < 2 ||
				matchMedia('(prefers-reduced-motion: reduce)').matches
			) {
				return;
			}
			this.autoplay = true;
			new IntersectionObserver(([entry]) => {
				this.offscreen = !entry.isIntersecting;
			}).observe(this.$el);
			this.$el.addEventListener('animationend', (event) => {
				if (event.animationName !== 'progress' || this.selected) return;
				this.slide = (this.slide + 1) % slide_count;
			});
		},
	}));
});

function can_edit_theme() {
	return (
		globalThis.top === globalThis.self &&
		/(?:^|;\s*)system_user=yes/.test(document.cookie)
	);
}

// Prefetch public guest storefront pages on hover or touchstart for instant navigation.
(() => {
	if (typeof document === 'undefined' || typeof location === 'undefined') {
		return;
	}
	// Skip prefetch for signed-in shoppers so hovers never trigger uncached per-user SSR renders.
	const userMatch = (document.cookie || '').match(/(?:^|;\s*)user_id=([^;]+)/);
	if (userMatch && decodeURIComponent(userMatch[1]) !== 'Guest') {
		return;
	}
	const conn = typeof navigator !== 'undefined' ? navigator.connection : null;
	if (conn && (conn.saveData || /(^|-)2g$/.test(conn.effectiveType || ''))) {
		return;
	}

	const prefetched = new Set();
	const MAX_PREFETCHES = 32;
	const LOCALE_PREFIX_RE = /^\/[a-z]{2}(?:-[a-z]{2,4})?(?=\/|$)/i;
	const SKIP_RE =
		/^\/(?:api|app|assets|desk|files|private|cart|checkout|account|login|signup|logout|track-order|storefront-cart|storefront-login|og-image|commera)\b/i;
	let timer = null;

	function prefetch(href) {
		if (!href || prefetched.size >= MAX_PREFETCHES || prefetched.has(href)) {
			return;
		}
		prefetched.add(href);
		const link = document.createElement('link');
		link.rel = 'prefetch';
		link.as = 'document';
		link.href = href;
		document.head.appendChild(link);
	}

	function resolve_anchor(target) {
		const anchor = target?.closest?.('a[href]');
		if (
			!anchor ||
			anchor.hasAttribute('download') ||
			(anchor.target && anchor.target !== '_self')
		) {
			return null;
		}
		let url;
		try {
			url = new URL(anchor.href, location.href);
		} catch {
			return null;
		}
		if (url.origin !== location.origin) return null;
		if (url.pathname === location.pathname && url.search === location.search) {
			return null;
		}
		const normalizedPath = url.pathname.replace(LOCALE_PREFIX_RE, '') || '/';
		if (SKIP_RE.test(url.pathname) || SKIP_RE.test(normalizedPath)) return null;
		return url.href;
	}

	document.addEventListener(
		'pointerenter',
		(event) => {
			if (event.pointerType === 'touch') return;
			const href = resolve_anchor(event.target);
			if (!href || prefetched.has(href)) return;
			clearTimeout(timer);
			timer = setTimeout(() => prefetch(href), 65);
		},
		true,
	);

	document.addEventListener(
		'pointerleave',
		() => {
			if (timer) {
				clearTimeout(timer);
				timer = null;
			}
		},
		true,
	);

	document.addEventListener(
		'touchstart',
		(event) => {
			const href = resolve_anchor(event.target);
			if (href) prefetch(href);
		},
		{ passive: true, capture: true },
	);
})();
