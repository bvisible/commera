//// Neoffice — added file (no upstream equivalent)
// The page that asks for a quote, and the quote's own; storefront.js and product_cards.js are loaded before.

const MAX_LINE_QUANTITY = 100;

function get_page_language() {
	return document.documentElement.lang || undefined;
}

// The lines asked about have left the cart. The header of a site made with the builder counts it by this event alone.
async function count_cart_again() {
	const store = Alpine.store('cart');
	await store.load();
	if (store.status !== 'ready') return;
	globalThis.dispatchEvent(
		new CustomEvent('commera:cart-updated', { detail: store.cart }),
	);
}

// `page` is commera/b2b/quote_request_page.py. Its `lines` are null when the cart is what the buyer asks about.
function quote_request(page) {
	return {
		...form_state(),
		lines: page.lines,
		form: {
			full_name: '',
			company: '',
			email: '',
			phone: '',
			needed_by: '',
			note: '',
			po_no: '',
			...page.person,
		},
		phone_country: page.phone_countries.find(
			(country) => country.name === page.country,
		)?.code,
		file: null,
		file_error: '',
		sent: null,
		sent_at: '',
		guard: null,

		init() {
			if (page.form) {
				this.guard = commera.guest_form.protect(this.$refs.form, page.form);
			}
		},

		get status() {
			return this.lines ? 'ready' : Alpine.store('cart').status;
		},

		get asked() {
			return (
				this.lines ??
				(Alpine.store('cart').cart?.lines ?? []).filter(
					(line) => line.selected !== false,
				)
			);
		},

		get count() {
			return this.asked.reduce((sum, line) => sum + line.qty, 0);
		},

		// "3 pieces". Boxes and pieces do not add up: the products are counted then, or the only one is named.
		count_in(words) {
			const { asked, count } = this;
			if (!asked.some((line) => line.sold_by))
				return (count === 1 ? words.one : words.many).replace('{0}', count);
			if (asked.length > 1) return words.products.replace('{0}', asked.length);
			return `${count} × ${asked[0].product?.title ?? asked[0].title}`;
		},

		// Nothing while one of the prices is for the merchant to give: a sum of the others would read as the answer.
		get total() {
			if (page.is_cart || this.asked.some((line) => !this.has_price(line)))
				return null;
			return this.asked.reduce((sum, line) => sum + line.amount, 0);
		},

		has_price(line) {
			return !line.on_request && line.available !== false;
		},

		money(amount) {
			return commera.format.money(
				amount,
				this.lines ? page.currency : Alpine.store('cart').cart?.currency,
			);
		},

		describe(line) {
			const size = line.product?.variant_title;
			if (line.sold_by)
				return [line.sold_by.count, size].filter(Boolean).join(' · ');
			return size ? `${line.qty} × ${size}` : `× ${line.qty}`;
		},

		change_quantity(line, step) {
			line.qty = Math.min(Math.max(line.qty + step, 1), MAX_LINE_QUANTITY);
			if (this.has_price(line)) line.amount = line.rate * line.qty;
		},

		pick_file(event) {
			const [file] = event.target.files;
			event.target.value = ''; // the same file can be chosen again once removed
			if (!file) return;
			const limit = page.max_file_bytes;
			this.file_error =
				file.size > limit
					? commera
							.t('This file is too large: {0} MB at most.')
							.replace('{0}', Math.floor(limit / 1024 / 1024))
					: '';
			if (this.file_error) return;
			this.file = file;
			this.error = ''; // the shop may have refused the one it replaces
		},

		get file_size() {
			const bytes = this.file?.size ?? 0;
			const [value, unit] =
				bytes < 1024 * 1024
					? [Math.max(bytes / 1024, 1), 'kilobyte']
					: [bytes / 1024 / 1024, 'megabyte'];
			return new Intl.NumberFormat(get_page_language(), {
				style: 'unit',
				unit,
				maximumFractionDigits: unit === 'megabyte' ? 1 : 0,
			}).format(value);
		},

		get full_phone() {
			const typed = this.form.phone.trim();
			if (/^(\+|00)/.test(typed)) return typed.replace(/^00/, '+');
			const digits = typed.replace(/\D/g, '').replace(/^0+/, '');
			const country = page.phone_countries.find(
				(option) => option.code === this.phone_country,
			);
			return digits ? `${country?.isd ?? ''} ${digits}`.trim() : '';
		},

		async send() {
			if (this.busy) return;
			const { note, needed_by, po_no, ...contact } = this.form;
			const answers = {
				contact: { ...contact, phone: this.full_phone },
				lines: this.lines?.map(({ item_code, qty }) => ({ item_code, qty })),
				note: note.trim() || undefined,
				needed_by: needed_by || undefined,
				po_no: po_no.trim() || undefined,
				source: page.source,
				file: this.file,
			};
			const post = (proof) => commera.quotes.ask(answers, proof);
			await this.submit(async () => {
				const sent = await (this.guard ? this.guard.send(post) : post());
				this.sent_at = new Intl.DateTimeFormat(get_page_language(), {
					timeStyle: 'short',
				}).format(new Date());
				this.sent = sent;
				if (!this.lines) count_cart_again();
				this.$nextTick(() => {
					globalThis.scrollTo?.(0, 0);
					this.$refs.sent?.focus({ preventScroll: true });
				});
			}, 'send');
		},
	};
}

// Upstream's payment leaves the page once it is taken. A page with an answer of its own to a refusal (`stay_on`) stays:
// its button must work again.
const pay_and_leave = globalThis.save_change_and_leave;
globalThis.save_change_and_leave = async (state, change, action) => {
	let stays = false;
	const change_or_stay = async () => {
		try {
			await change();
		} catch (error) {
			stays = await state.stay_on?.(error);
			if (!stays) throw error;
		}
	};
	await pay_and_leave(state, change_or_stay, action);
	if (stays) state.busy = false;
};

// `config` is upstream's, with the `key` of the link, `needs_acceptance`, and what an address typed here needs.
function quote_page(config) {
	const blank_address = () => ({
		company: config.address_title || '',
		address_line1: '',
		house_number: '',
		address_line2: '',
		city: '',
		state: '',
		pincode: '',
		country: config.default_country || '',
		phone: '',
	});
	return extend_component(globalThis.quote_review_pay(config), {
		needs_acceptance: Boolean(config.needs_acceptance),
		types_address: Boolean(config.types_address),
		address_error: config.address_error || '',
		// Given here, and the quote was not made for it: the shop answers with one that is.
		asked_address: config.asked_address ?? null,
		// The payment opens under the lines once the buyer accepts.
		opened: Boolean(config.asked_address),
		same_billing: true,
		shipping: blank_address(),
		billing: blank_address(),
		swiss: config.swiss ?? null,
		geo: { shipping: blank_geo(), billing: blank_geo() },

		init() {
			// Back from the order, the browser shows the page as it was: a quote still to pay.
			globalThis.addEventListener('pageshow', (event) => {
				if (event.persisted) globalThis.location.reload();
			});
		},

		// What the server says once the quote is accepted, or its address given.
		take(quote) {
			const checkout = quote.checkout ?? {};
			this.needs_acceptance = Boolean(quote.needs_acceptance);
			this.summary = quote.summary ?? {};
			this.fallback_total = quote.grand_total;
			this.payment_methods = checkout.payment_methods ?? [];
			this.needs_address = Boolean(checkout.needs_address);
			this.types_address = Boolean(checkout.types_address);
			this.address_error = checkout.address_error ?? '';
			this.asked_address = checkout.asked_address ?? null;
			this.no_payment_due = quote.grand_total === 0 && !this.address_error;
			this.addresses = checkout.saved_addresses ?? [];
			this.selected_address = this.addresses[0]?.name ?? '';
			this.adding_address = this.needs_address && !this.addresses.length;
			this.quoted_address = quote.shipping_address?.lines ?? null;
			this.quoted_address_name = quote.shipping_address?.name ?? '';
			this.can_change = Boolean(checkout.can_change);
			this.changing = false;
			if (!this.payment_methods.some((row) => row.id === this.payment_method)) {
				this.payment_method =
					this.payment_methods.length === 1 ? this.payment_methods[0].id : '';
			}
		},

		quoted_address: config.quoted_address ?? null,
		quoted_address_name: config.quoted_address_name ?? '',
		can_change: Boolean(config.can_change),
		// Another address of the account is being picked for a quote that has one.
		changing: false,
		asked_before: null,

		// By the link an address is typed on this page, never picked among those of a customer.
		get asks_address() {
			return this.types_address && this.needs_address && !this.waits;
		},

		// The next press gives an address instead of paying.
		get gives_address() {
			return this.asks_address || this.changing;
		},

		// Nothing to press yet: no address chosen, or no way to pay.
		get is_held() {
			if (this.busy || this.address_error) return true;
			if (!this.opened || this.asks_address) return false;
			if (this.changing) return this.adding_address || !this.selected_address;
			return (
				this.address_pending ||
				(!this.no_payment_due && !this.payment_methods.length)
			);
		},

		// Nothing to pay before the new quote, unless this one has an address of its own.
		get waits() {
			return Boolean(this.asked_address) && this.needs_address;
		},

		use_another_address() {
			this.clear_error();
			this.asked_address = null;
		},

		// The server refuses to be paid for an address of the account that the quote was not made for: it is given then.
		async stay_on(error) {
			if (error.exc_type !== 'QuoteTermsError') return false;
			this.take(
				await commera.quotes.set_address({
					quote_name: this.quote_name,
					saved_address: this.selected_address,
				}),
			);
			return true;
		},

		// The first press accepts and shows the address, the method and its total; the next one pays what was read.
		async accept_and_pay() {
			if (this.busy) return;
			if (this.opened) {
				await this.confirm();
				return;
			}
			if (this.needs_acceptance) {
				await this.submit(
					async () =>
						this.take(await commera.quotes.accept(this.quote_name, config.key)),
					'pay',
				);
				if (this.needs_acceptance) return;
			}
			this.opened = true;
			this.$nextTick(() => {
				this.$refs.payment?.scrollIntoView({
					behavior: 'smooth',
					block: 'start',
				});
				this.$refs.payment
					?.querySelector('input, select')
					?.focus({ preventScroll: true });
			});
		},

		async confirm() {
			if (this.asks_address) {
				// The fields say themselves which one is missing.
				if (!this.$refs.typed_address.reportValidity()) return;
				// The next press names what it does: « Pay CHF … », or « Place order ».
				await this.give_address();
				return;
			}
			if (this.changing) {
				await this.submit(
					async () =>
						this.take(
							await commera.quotes.set_address({
								quote_name: this.quote_name,
								saved_address: this.selected_address,
							}),
						),
					'pay',
				);
				return;
			}
			await this.pay();
		},

		async give_address() {
			this.field_error = 'address';
			await this.submit(async () => {
				this.take(
					await commera.quotes.set_address({
						quote_name: this.quote_name,
						key: config.key,
						address: this.shipping,
						billing_address: this.same_billing ? undefined : this.billing,
					}),
				);
				this.field_error = '';
			}, 'pay');
		},

		change_address() {
			this.clear_error();
			if (this.types_address) {
				this.asked_before = this.asked_address;
				this.asked_address = null;
				this.needs_address = true;
				return;
			}
			const other = this.addresses.find(
				(address) => address.name !== this.quoted_address_name,
			);
			this.selected_address = other?.name ?? '';
			this.adding_address = !other;
			this.changing = true;
		},

		keep_address() {
			this.clear_error();
			if (this.types_address) {
				this.asked_address = this.asked_before;
				this.needs_address = false;
			}
			this.adding_address = false;
			this.changing = false;
		},

		swiss_form(kind) {
			return Boolean(this.swiss) && this[kind].country === SWITZERLAND;
		},

		geo_input(kind) {
			geo_input(this.geo[kind], this.swiss, this[kind]);
		},

		geo_enter(kind, event) {
			geo_enter(this.geo[kind], this.swiss, this[kind], event);
		},

		geo_move(kind, step) {
			geo_move(this.geo[kind], step);
		},

		geo_pick(kind, item) {
			geo_pick(this.geo[kind], this.swiss, this[kind], item);
		},

		geo_close(kind) {
			geo_close(this.geo[kind]);
		},
	});
}

document.addEventListener('alpine:init', () => {
	Alpine.data('quote_request', quote_request);
	Alpine.data('quote_page', quote_page);
});
