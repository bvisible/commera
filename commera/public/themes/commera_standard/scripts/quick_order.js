//// Neoffice — added file (no upstream equivalent)
// The shop's quick order (commera/quick_order.py, themes/commera_standard/pages/quick_order.html): a reference typed
// or scanned opens the grid of its model, the quantities are entered at the keyboard, one send fills the cart.
// storefront.js is loaded before: `commera.format` is its.

const QUICK_ORDER_METHODS = '/api/method/commera.quick_order.';
const QUICK_ORDER_DRAFT = 'commera:quick-order-draft';
const QUICK_ORDER_FEW_LEFT = 3;
const QUICK_ORDER_SEARCH_DELAY = 200;
const QUICK_ORDER_SIZE = 'Size';

function quick_order_fill(text, ...values) {
	return values.reduce(
		(out, value, index) => out.replaceAll(`{${index}}`, value),
		text,
	);
}

// What Frappe says of a refused call, as one line.
function quick_order_error(body, fallback) {
	try {
		const messages = JSON.parse(body?._server_messages ?? '[]');
		const first = messages.length ? JSON.parse(messages[0]).message : '';
		const text = new DOMParser()
			.parseFromString(first, 'text/html')
			.body.textContent.trim();
		return text || fallback;
	} catch {
		return fallback;
	}
}

async function quick_order_call(method, params, fallback) {
	let response;
	try {
		response = await fetch(QUICK_ORDER_METHODS + method, {
			method: 'POST',
			headers: {
				'Content-Type': 'application/json',
				Accept: 'application/json',
				// As in storefront.js: a page of the shop gives the token in its own configuration.
				'X-Frappe-CSRF-Token':
					globalThis.commera_storefront_config?.csrf_token ??
					globalThis.frappe?.csrf_token ??
					'',
			},
			body: JSON.stringify(params),
		});
	} catch {
		throw new Error(fallback);
	}
	const body = await response.json().catch(() => ({}));
	if (!response.ok) throw new Error(quick_order_error(body, fallback));
	return body.message;
}

function quick_order_read_draft() {
	try {
		const draft = JSON.parse(localStorage.getItem(QUICK_ORDER_DRAFT));
		return draft?.models?.length ? draft : null;
	} catch {
		return null;
	}
}

function quick_order_write_draft(draft) {
	try {
		if (draft) localStorage.setItem(QUICK_ORDER_DRAFT, JSON.stringify(draft));
		else localStorage.removeItem(QUICK_ORDER_DRAFT);
	} catch {
		// A private window keeps nothing: the entry is simply not kept.
	}
}

// The grid of a model: colours as rows, sizes as columns; an axis the model does not have is one blank row or column.
function quick_order_model(matrix, labels) {
	const colour = matrix.attributes.find((axis) => axis.attribute !== QUICK_ORDER_SIZE);
	const size = matrix.attributes.find((axis) => axis.attribute === QUICK_ORDER_SIZE);
	const cols = size
		? size.values.map((value) => ({ value, label: size.labels?.[value] ?? value }))
		: [{ value: '', label: '' }];
	const rows = colour
		? colour.values.map((value) => ({
				value,
				label: colour.labels?.[value] ?? value,
				swatch: colour.swatches?.[value] ?? null,
			}))
		: [{ value: '', label: '', swatch: null }];
	const place = new Map(
		matrix.variants.map((cell) => [
			`${colour ? (cell.attrs[colour.attribute] ?? '') : ''}\u0000${size ? (cell.attrs[QUICK_ORDER_SIZE] ?? '') : ''}`,
			cell,
		]),
	);
	for (const row of rows) {
		row.cells = cols.map((col) => place.get(`${row.value}\u0000${col.value}`) ?? null);
	}
	const priced = matrix.variants.filter((cell) => cell.price !== null);
	const uniform = new Set(priced.map((cell) => cell.price)).size <= 1;
	const first = priced[0];
	return {
		style: matrix.template.item_code,
		name: matrix.template.name,
		image: matrix.template.image,
		route: matrix.template.route,
		meta:
			matrix.variants.length > 1
				? `${matrix.template.item_code} · ${quick_order_fill(labels.variant_count, matrix.variants.length)}`
				: matrix.template.item_code,
		variants: matrix.variants,
		by_code: Object.fromEntries(matrix.variants.map((cell) => [cell.item_code, cell])),
		rows,
		cols,
		has_size_axis: Boolean(size),
		price_per_cell: !uniform,
		price_text: uniform && first ? first.formatted_price : '',
		struck_text: uniform && first ? (first.formatted_list_price ?? '') : '',
		q: {},
		capped: {},
	};
}

// `page` is commera/quick_order.py's get_page(), with its labels.
function quick_order(page) {
	return {
		page,
		labels: page.labels,
		query: '',
		suggestions: [],
		highlighted: -1,
		listing: false,
		searching: false,
		pending: false,
		search_timer: null,
		search_serial: 0,
		opening: false,
		sending: false,
		full: false,
		message: '',
		report: null,
		draft: null,
		models: [],
		names: {},

		init() {
			this.draft = quick_order_read_draft();
			this.$watch('full', (full) => {
				document.body.style.overflow = full ? 'hidden' : '';
			});
		},

		fill(text, ...values) {
			return quick_order_fill(text, ...values);
		},

		money(amount) {
			return commera.format.money(amount, this.page.currency);
		},

		// ---- what was typed

		typed() {
			this.message = '';
			this.pending = true;
			clearTimeout(this.search_timer);
			this.search_timer = setTimeout(
				() => this.search(),
				QUICK_ORDER_SEARCH_DELAY,
			);
		},

		async search() {
			clearTimeout(this.search_timer);
			this.pending = false;
			const query = this.query.trim();
			const serial = ++this.search_serial;
			if (query.length < 2) {
				this.suggestions = [];
				this.highlighted = -1;
				this.listing = false;
				this.searching = false;
				return [];
			}
			this.searching = true;
			try {
				const cards = await quick_order_call(
					'search_references',
					{ query, limit: this.page.search_limit },
					this.labels.error,
				);
				if (serial === this.search_serial) {
					this.suggestions = cards;
					this.highlighted = cards.length ? 0 : -1;
					this.listing = cards.length > 0;
				}
				return cards;
			} catch (error) {
				if (serial === this.search_serial) this.message = error.message;
				return [];
			} finally {
				if (serial === this.search_serial) this.searching = false;
			}
		},

		// Enter alone is the field's; with Ctrl or Cmd it is the page's, which sends: the field leaves it alone.
		enter_in_search(event) {
			if (event.ctrlKey || event.metaKey) return;
			event.preventDefault();
			this.submit();
		},

		// Enter opens what is highlighted; a code typed whole or scanned opens its model.
		async submit() {
			const query = this.query.trim();
			if (!query) return;
			// A search on its way has not filled the list yet: what it holds is of the letters before.
			const cards =
				this.pending || this.searching ? await this.search() : this.suggestions;
			const card = cards[this.highlighted >= 0 ? this.highlighted : 0];
			if (card) {
				await this.open_card(card);
				return;
			}
			await this.explain_nothing(query);
		},

		async explain_nothing(query) {
			const found = await quick_order_call(
				'resolve_code',
				{ code: query },
				this.labels.error,
			).catch(() => null);
			if (found?.ambiguous) this.message = this.labels.ambiguous_code;
			else if (/\s/.test(query))
				this.message = this.fill(this.labels.no_result, query);
			else this.message = this.fill(this.labels.unknown_code, query);
		},

		move(direction) {
			if (!this.suggestions.length) return;
			this.listing = true;
			const count = this.suggestions.length;
			this.highlighted = (this.highlighted + direction + count) % count;
		},

		close_list() {
			this.listing = false;
		},

		leave_search() {
			if (this.listing) this.close_list();
			else this.query = '';
		},

		// The keys of the page are the page's: not those of a window opened over it (the cart, the sign-in).
		// A click on its text gives the focus to what holds the page (`main`): that is the page too.
		in_page() {
			const active = document.activeElement;
			return !active || active.contains(this.$root) || this.$root.contains(active);
		},

		to_search() {
			const search = this.$refs.search;
			if (this.in_page() && document.activeElement !== search) {
				search.focus();
				search.select();
			}
		},

		toggle_full() {
			this.full = !this.full;
		},

		// ---- the models

		async open_card(card) {
			this.query = '';
			this.suggestions = [];
			this.listing = false;
			if (card.kind === 'variant') await this.open_model(card.template, card.item_code);
			else await this.open_model(card.item_code, null);
		},

		async open_model(style, item_code) {
			this.message = '';
			if (!this.models.some((model) => model.style === style)) {
				this.opening = true;
				try {
					this.add_model(await this.fetch_matrix(style));
				} catch (error) {
					this.message = error.message;
					return;
				} finally {
					this.opening = false;
				}
			}
			await this.$nextTick();
			this.focus_cell(style, item_code);
		},

		fetch_matrix(style) {
			return quick_order_call(
				'get_matrix',
				{ template: style },
				this.labels.model_unavailable,
			);
		},

		add_model(matrix) {
			for (const cell of matrix.variants) this.names[cell.item_code] = cell.item_name;
			this.models.unshift(quick_order_model(matrix, this.labels));
			return this.models[0];
		},

		focus_cell(style, item_code) {
			const model = this.$root.querySelector(
				`[data-qo-model="${CSS.escape(style)}"]`,
			);
			if (!model) return;
			const cells = [...model.querySelectorAll('input[data-qo-cell]:not(:disabled)')];
			const cell =
				cells.find((input) => input.dataset.qoCell === item_code) ?? cells[0];
			model.scrollIntoView({ block: 'nearest' });
			cell?.focus();
		},

		close(model) {
			this.models = this.models.filter((each) => each.style !== model.style);
			this.save_draft();
		},

		zero(model) {
			model.q = {};
			model.capped = {};
			this.save_draft();
		},

		clear_all() {
			this.models = [];
			this.save_draft();
		},

		// ---- the cells

		state(cell) {
			if (cell.price === null)
				return { disabled: true, tone: 'qo-out', text: this.labels.on_request };
			if (cell.stock === null)
				return { disabled: false, tone: '', text: this.labels.in_stock };
			const stock = Math.floor(cell.stock);
			if (stock <= 0)
				return { disabled: true, tone: 'qo-out', text: this.labels.sold_out };
			if (stock <= QUICK_ORDER_FEW_LEFT)
				return {
					disabled: false,
					tone: 'qo-low',
					text: this.fill(this.labels.few_left, stock),
				};
			return {
				disabled: false,
				tone: '',
				text: this.fill(this.labels.available, stock),
			};
		},

		limit(cell) {
			return cell.stock === null ? Infinity : Math.floor(cell.stock);
		},

		set_quantity(model, cell, value) {
			this.draft = null;
			let quantity = Math.max(0, Math.floor(Number(value) || 0));
			const limit = this.limit(cell);
			if (quantity > limit) {
				quantity = limit;
				model.capped[cell.item_code] = limit;
			} else {
				delete model.capped[cell.item_code];
			}
			if (quantity) model.q[cell.item_code] = quantity;
			else delete model.q[cell.item_code];
			this.save_draft();
		},

		step(model, cell, direction) {
			this.set_quantity(model, cell, (model.q[cell.item_code] || 0) + direction);
		},

		enter_in_cell(event) {
			if (event.ctrlKey || event.metaKey) return;
			event.preventDefault();
			this.next_cell(event.target);
		},

		next_cell(input) {
			const inputs = [
				...this.$root.querySelectorAll('input[data-qo-cell]:not(:disabled)'),
			];
			const next = inputs[inputs.indexOf(input) + 1];
			if (next) next.focus();
			else this.to_search();
		},

		cell_label(model, row, cell) {
			const col = model.cols[row.cells.indexOf(cell)];
			return [model.name, row.label, col?.label].filter(Boolean).join(' ');
		},

		swatch_style(swatch) {
			if (swatch?.image)
				return `background-image: url("${encodeURI(swatch.image).replaceAll('"', '')}"); background-size: cover`;
			if (swatch?.color && CSS.supports('color', swatch.color))
				return `background: ${swatch.color}`;
			return '';
		},

		// ---- the sums

		model_pieces(model) {
			return Object.values(model.q).reduce((sum, quantity) => sum + quantity, 0);
		},

		model_total(model) {
			return model.variants.reduce(
				(sum, cell) => sum + (model.q[cell.item_code] || 0) * (cell.price ?? 0),
				0,
			);
		},

		row_text(model, row) {
			const pieces = row.cells.reduce(
				(sum, cell) => sum + (cell ? model.q[cell.item_code] || 0 : 0),
				0,
			);
			return pieces ? `${pieces} ${this.labels.pieces}` : '';
		},

		capped_text(model) {
			const limits = Object.values(model.capped);
			return limits.length
				? this.fill(this.labels.capped, limits[limits.length - 1])
				: '';
		},

		get pieces() {
			return this.models.reduce((sum, model) => sum + this.model_pieces(model), 0);
		},

		get line_count() {
			return this.models.reduce((sum, model) => sum + Object.keys(model.q).length, 0);
		},

		get total() {
			return this.models.reduce((sum, model) => sum + this.model_total(model), 0);
		},

		// ---- the send

		async send(only = null) {
			if (this.sending || !this.in_page()) return;
			const models = only ? [only] : this.models;
			const lines = models.flatMap((model) =>
				Object.entries(model.q).map(([item_code, qty]) => ({ item_code, qty })),
			);
			this.message = '';
			if (!lines.length) {
				this.message = this.labels.nothing_to_send;
				return;
			}
			if (lines.length > this.page.max_lines) {
				this.message = this.fill(this.labels.too_many, this.page.max_lines);
				return;
			}
			this.sending = true;
			try {
				const answer = await quick_order_call('add_lines', { lines }, this.labels.error);
				this.report = this.build_report(answer);
				if (answer.added.length) {
					if (only) this.close(only);
					else this.models = [];
					this.save_draft();
					await this.refresh_cart();
				}
				globalThis.scrollTo({ top: 0, behavior: 'smooth' });
			} catch (error) {
				this.message = error.message;
			} finally {
				this.sending = false;
			}
		},

		build_report(answer) {
			const name = (item_code) => this.names[item_code] ?? item_code;
			const pieces = answer.added.reduce((sum, line) => sum + line.qty, 0);
			return {
				added_text: pieces ? this.fill(this.labels.added, pieces) : '',
				capped: answer.capped.map((line) =>
					this.fill(
						this.labels.capped_line,
						name(line.item_code),
						line.asked,
						line.kept,
						line.available,
					),
				),
				refused: answer.refused.map((line) => `${name(line.item_code)}: ${line.reason}`),
				cart_url: answer.cart.url,
			};
		},

		// The header counts the cart by this event alone, as after a quote is asked.
		async refresh_cart() {
			const store = globalThis.Alpine?.store('cart');
			if (!store?.load) return;
			await store.load();
			if (store.status === 'ready') {
				globalThis.dispatchEvent(
					new CustomEvent('commera:cart-updated', { detail: store.cart }),
				);
			}
		},

		// ---- the entry kept on this device

		save_draft() {
			const entries = this.models
				.filter((model) => Object.keys(model.q).length)
				.map((model) => ({ style: model.style, q: Object.assign({}, model.q) }));
			if (!entries.length) {
				quick_order_write_draft(null);
				return;
			}
			quick_order_write_draft({
				saved_at: new Date().toISOString(),
				models: entries,
				lines: this.line_count,
				pieces: this.pieces,
			});
		},

		get draft_text() {
			if (!this.draft) return '';
			const day = new Date(this.draft.saved_at).toLocaleDateString(
				document.documentElement.lang || undefined,
				{ day: 'numeric', month: 'long' },
			);
			return this.fill(this.labels.resume, day, this.draft.lines, this.draft.pieces);
		},

		forget_draft() {
			quick_order_write_draft(null);
			this.draft = null;
		},

		async resume() {
			const draft = this.draft;
			this.draft = null;
			if (!draft) return;
			this.opening = true;
			try {
				const matrices = await Promise.all(
					draft.models.map((entry) => this.fetch_matrix(entry.style).catch(() => null)),
				);
				// The newest model is first on screen: add the oldest first.
				for (let at = matrices.length - 1; at >= 0; at--) {
					if (!matrices[at]) continue;
					const model = this.add_model(matrices[at]);
					for (const [item_code, quantity] of Object.entries(draft.models[at].q)) {
						const cell = model.by_code[item_code];
						if (cell && !this.state(cell).disabled) this.set_quantity(model, cell, quantity);
					}
				}
			} finally {
				this.opening = false;
			}
			this.save_draft();
		},
	};
}
