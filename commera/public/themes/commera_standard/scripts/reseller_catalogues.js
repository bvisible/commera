//// Neoffice — added file (no upstream equivalent). The pages « Catalogues » of a reseller's account.
// storefront.js is loaded before; every price and every sheet shown here comes from the server.

const SHEET_WIDTH = 620; // units of an A4 page, as templates/reseller_catalogues/paper.css draws it
const SHEET_STYLES =
	':host{display:block}.sheet{width:620px;height:876.6px;transform-origin:0 0;background:#fff;overflow:hidden}';
const FIRST_CARDS = 24;
const UNFOLDED_CATEGORIES = 24;
const POLL_SECONDS = 3;
const TYPING_PAUSE = 450;

const sheet_sizes = new ResizeObserver((entries) => {
	for (const { target } of entries) fit_sheet(target);
});

function fit_sheet(box) {
	const sheet = box.shadowRoot?.querySelector('.sheet');
	if (sheet) sheet.style.transform = `scale(${box.clientWidth / SHEET_WIDTH})`;
}

// A page of a catalogue, drawn small. It lives in a shadow root: neither the theme's styles nor the page's reach the other.
function draw_sheet(box, styles, html) {
	const root = box.shadowRoot ?? box.attachShadow({ mode: 'open' });
	root.innerHTML = html
		? `<style>${SHEET_STYLES}${styles}</style><div class="sheet" dir="ltr" inert>${html}</div>`
		: '';
	sheet_sizes.observe(box);
	fit_sheet(box);
}

// The answers of a page that is being typed in: only the one of the last question counts.
function latest_answer() {
	let asked = 0;
	return async (question) => {
		asked += 1;
		const mine = asked;
		try {
			const answer = await question();
			return mine === asked ? answer : undefined;
		} catch (error) {
			if (mine === asked) throw error;
		}
	};
}

function after_a_pause(call, wait = TYPING_PAUSE) {
	let timer = null;
	return () => {
		clearTimeout(timer);
		timer = setTimeout(call, wait);
	};
}

async function copy_text(text, field) {
	try {
		await globalThis.navigator.clipboard.writeText(text);
		return true;
	} catch {
		field?.select(); // no clipboard for this page: the text is selected, to copy by hand
		return false;
	}
}

function read_as_address(file) {
	return new Promise((resolve, reject) => {
		const reader = new FileReader();
		reader.onload = () => resolve(reader.result);
		reader.onerror = () => reject(reader.error);
		reader.readAsDataURL(file);
	});
}

// Asks again while something is being made and the page is looked at.
function watch_making(load, is_making) {
	let timer = null;
	const look = async () => {
		timer = null;
		if (!document.hidden) await load().catch(() => {});
		start();
	};
	const start = () => {
		if (!timer && is_making()) timer = setTimeout(look, POLL_SECONDS * 1000);
	};
	return start;
}

// ---- The first steps ------------------------------------------------------------------------------------------------------

function catalogue_example(sheets) {
	return {
		draw(box, which) {
			draw_sheet(box, sheets.styles, sheets[which]);
		},
	};
}

// ---- The brand ------------------------------------------------------------------------------------------------------------

function catalogue_brand({ values, logo, logo_limit, next }) {
	const last = latest_answer();
	return {
		...form_state(),
		values,
		logo,
		// The new picture as the server cleaned it, sent with the brand; '' while the saved one stays.
		new_logo: '',
		remove_logo: false,
		reading: false,
		sheets: { styles: '', cover: '', page: '' },
		drawing: true,

		init() {
			const draw = after_a_pause(() => this.draw());
			this.$watch('values', () => {
				this.saved = false;
				draw();
			});
			this.draw();
		},

		get picture() {
			return {
				image: this.new_logo || undefined,
				remove_logo: this.remove_logo,
			};
		},

		async draw() {
			this.drawing = true;
			try {
				const sheets = await last(() =>
					commera.reseller_catalogues.preview_brand(this.values, this.picture),
				);
				if (!sheets) return;
				this.sheets = sheets;
				this.drawing = false;
			} catch {
				this.drawing = false; // what is wrong with a box is said when the brand is saved
			}
		},

		async pick_logo(input) {
			const [file] = input.files;
			input.value = '';
			if (!file) return;
			this.error = '';
			if (file.size > logo_limit) {
				this.error = commera.t('This logo is too large: 2 MB at most.');
				return;
			}
			this.reading = true;
			try {
				const { logo: clean } = await commera.reseller_catalogues.clean_logo(
					await read_as_address(file),
				);
				this.logo = clean;
				this.new_logo = clean;
				this.remove_logo = false;
				this.saved = false;
				await this.draw();
			} catch (error) {
				this.error = error.message;
			} finally {
				this.reading = false;
			}
		},

		take_logo_off() {
			this.logo = '';
			this.new_logo = '';
			this.remove_logo = true;
			this.saved = false;
			this.draw();
		},

		async save() {
			await this.submit(async () => {
				await commera.reseller_catalogues.save_brand(this.values, this.picture);
				if (next) {
					location.assign(next);
					return;
				}
				this.new_logo = '';
				this.remove_logo = false;
				this.saved = true;
			});
		},
	};
}

// ---- The margins ----------------------------------------------------------------------------------------------------------

const MARGIN_KINDS = {
	category: 'Item Group',
	brand: 'Brand',
	product: 'Style Attribute Variant',
};

function catalogue_margins({
	percent,
	rounding,
	with_vat,
	rules,
	next,
	offer,
}) {
	const last = latest_answer();
	return {
		...form_state(),
		percent,
		rounding,
		with_vat: Boolean(with_vat),
		rules,
		examples: [],
		loading: true,
		// The window that adds a margin of its own.
		adding: false,
		kind: 'category',
		target: '',
		own_percent: percent,
		details: false, // on a phone, the rounding and the VAT unfold
		...product_finder(),

		init() {
			const price = after_a_pause(() => this.price());
			for (const field of ['percent', 'rounding', 'with_vat', 'rules']) {
				this.$watch(field, () => {
					this.saved = false;
					price();
				});
			}
			this.$watch('kind', () => {
				this.target = '';
			});
			this.price();
		},

		get margins() {
			const { percent, rounding, with_vat, rules } = this;
			return { percent, rounding, with_vat, rules };
		},

		async price() {
			try {
				const answer = await last(() =>
					commera.reseller_catalogues.price_examples(this.margins),
				);
				if (!answer) return;
				this.examples = answer.rows;
				this.error = '';
			} catch (error) {
				this.error = error.message;
			}
			this.loading = false;
		},

		// « Rounded to the franc, VAT included »: the two choices in a line, on a phone.
		said(roundings, [vat_included, without_vat]) {
			const vat = vat_included && (this.with_vat ? vat_included : without_vat);
			return [roundings[this.rounding], vat].filter(Boolean).join(', ');
		},

		open_adding() {
			this.kind = 'category';
			this.target = '';
			this.own_percent = this.percent;
			this.forget_search();
			this.adding = true;
		},

		has_own(kind, target) {
			return this.rules.some(
				(rule) => rule.kind === MARGIN_KINDS[kind] && rule.target === target,
			);
		},

		add(target, label, image = '') {
			if (!target || this.has_own(this.kind, target)) return;
			this.rules.push({
				kind: MARGIN_KINDS[this.kind],
				target,
				label,
				image,
				percent: this.own_percent,
			});
			this.adding = false;
		},

		add_chosen() {
			const list = this.kind === 'category' ? offer.categories : offer.brands;
			const found = list.find((entry) => entry.name === this.target);
			if (found) this.add(found.name, found.label);
		},

		remove(index) {
			this.rules.splice(index, 1);
		},

		async save() {
			await this.submit(async () => {
				await commera.reseller_catalogues.save_margins(this.margins);
				if (next) {
					location.assign(next);
					return;
				}
				this.saved = true;
			});
		},
	};
}

// ---- A product found by its name ------------------------------------------------------------------------------------------

function product_finder() {
	const last = latest_answer();
	return {
		query: '',
		found: [],
		searched: false,

		async find_products() {
			const text = this.query.trim();
			if (text.length < 2) {
				this.found = [];
				this.searched = false;
				return;
			}
			try {
				const found = await last(() =>
					commera.reseller_catalogues.search_products(text),
				);
				if (!found) return;
				this.found = found;
				this.searched = true;
			} catch {
				this.found = [];
			}
		},

		// The next name typed takes the place of this one. A phone would only open its keyboard over the answers.
		search_another(box) {
			if (!matchMedia('(pointer: fine)').matches) return;
			this.$nextTick(() => {
				if (!box.offsetParent) return;
				box.focus();
				box.select();
			});
		},

		forget_search() {
			this.query = '';
			this.found = [];
			this.searched = false;
		},
	};
}

// ---- Making a catalogue, or a feed ----------------------------------------------------------------------------------------

function catalogue_maker(page) {
	const last_choice = latest_answer();
	const last_preview = latest_answer();
	const parents = new Map(
		page.offer.categories.map((category) => [category.name, category.parent]),
	);

	return {
		...form_state(),
		...product_finder(),
		step: 1,
		title: page.title,
		chosen: page.chosen,
		options: page.options,
		choice: { count: 0, said: '', summary: '', refusal: '', products: [] },
		shown: FIRST_CARDS,
		reading: true,
		drawn: null,
		drawing: false,
		picking: false, // the window of categories, on a phone
		naming: false,
		all_brands: false,
		folds: page.offer.categories.length > UNFOLDED_CATEGORIES,
		unfolded: [],
		address: '', // of the feed just made, told once
		copied: false,

		init() {
			for (const name of this.chosen.categories) {
				for (let at = parents.get(name); at; at = parents.get(at)) {
					this.unfolded.push(at);
				}
			}
			history.replaceState({ catalogue_step: 1 }, '');
			this.read();
			const draw = after_a_pause(() => this.draw(), 250);
			for (const field of [
				'format',
				'prices',
				'layout',
				'order_form',
				'language',
			]) {
				this.$watch(`options.${field}`, draw);
			}
			this.$watch(
				'title',
				after_a_pause(() => this.draw()),
			);
			globalThis.addEventListener('popstate', (event) => {
				this.step = event.state?.catalogue_step ?? 1;
			});
			globalThis.addEventListener('beforeunload', (event) => {
				if (this.changed && !this.busy && !this.address) event.preventDefault();
			});
		},

		changed: false,

		end_naming() {
			this.title = this.title.trim() || page.title;
			this.naming = false;
		},

		get is_pdf() {
			return this.options.format === 'PDF';
		},

		get needs_brand() {
			return this.is_pdf && !page.brand_saved;
		},

		// ---- What it holds

		is_in(name) {
			for (let at = name; at; at = parents.get(at)) {
				if (this.chosen.categories.includes(at)) return true;
			}
			return false;
		},

		holds_some(name) {
			return this.chosen.categories.some((chosen) => {
				for (let at = parents.get(chosen); at; at = parents.get(at)) {
					if (at === name) return true;
				}
				return false;
			});
		},

		children_of(name) {
			return page.offer.categories
				.filter((category) => category.parent === name)
				.map((category) => category.name);
		},

		has_children(name) {
			return this.children_of(name).length > 0;
		},

		toggle_fold(name) {
			this.unfolded = this.unfolded.includes(name)
				? this.unfolded.filter((other) => other !== name)
				: [...this.unfolded, name];
		},

		// A long list of categories shows what is under one when it is asked for.
		is_unfolded(name) {
			if (!this.folds) return true;
			for (let at = name; at; at = parents.get(at)) {
				if (!this.unfolded.includes(at)) return false;
			}
			return true;
		},

		toggle_category(name) {
			const chosen = new Set(this.chosen.categories);
			if (this.is_in(name)) {
				// Taken out of a whole that was ticked: the whole gives way to its other parts.
				let at = name;
				while (at && !chosen.has(at)) {
					for (const other of this.children_of(parents.get(at))) {
						if (other !== at) chosen.add(other);
					}
					at = parents.get(at);
				}
				chosen.delete(at);
			} else {
				chosen.add(name);
				for (const other of [...chosen]) {
					if (other !== name && this.is_under(other, name))
						chosen.delete(other);
				}
			}
			this.chosen.categories = [...chosen];
			this.read_again();
		},

		is_under(name, above) {
			for (let at = parents.get(name); at; at = parents.get(at)) {
				if (at === above) return true;
			}
			return false;
		},

		toggle_brand(name) {
			this.chosen.brands = this.chosen.brands.includes(name)
				? this.chosen.brands.filter((brand) => brand !== name)
				: [...this.chosen.brands, name];
			this.read_again();
		},

		has_product(name) {
			return (
				this.chosen.products.includes(name) ||
				this.choice.products.some((product) => product.name === name)
			);
		},

		add_product(name) {
			this.chosen.removed = this.chosen.removed.filter(
				(removed) => removed !== name,
			);
			if (!this.has_product(name)) this.chosen.products.push(name);
			this.read_again();
		},

		take_out(name) {
			this.chosen.products = this.chosen.products.filter(
				(product) => product !== name,
			);
			if (this.chosen.categories.length || this.chosen.brands.length) {
				this.chosen.removed = [...new Set([...this.chosen.removed, name])];
			}
			this.choice.products = this.choice.products.filter(
				(product) => product.name !== name,
			);
			this.read_again();
		},

		put_back() {
			this.chosen.removed = [];
			this.read_again();
		},

		// The categories and the brands ticked, as chips on a phone.
		get ticked() {
			const named = (list, kind) =>
				list
					.filter((entry) => this.chosen[kind].includes(entry.name))
					.map(({ name, label, count }) => ({ name, label, count, kind }));
			return [
				...named(page.offer.categories, 'categories'),
				...named(page.offer.brands, 'brands'),
			];
		},

		untick({ kind, name }) {
			if (kind === 'brands') this.toggle_brand(name);
			else this.toggle_category(name);
		},

		read_again() {
			this.changed = true;
			this.read();
		},

		async read() {
			this.reading = true;
			try {
				const choice = await last_choice(() =>
					commera.reseller_catalogues.read_choice(this.chosen, this.shown),
				);
				if (!choice) return;
				this.choice = choice;
				this.error = '';
			} catch (error) {
				this.error = error.message;
			}
			this.reading = false;
		},

		show_more() {
			this.shown += FIRST_CARDS * 2;
			this.read();
		},

		// ---- How it looks

		go_on() {
			if (!this.choice.count || this.choice.refusal) return;
			this.step = 2;
			history.pushState({ catalogue_step: 2 }, '');
			globalThis.scrollTo({ top: 0 });
			this.draw();
		},

		go_back() {
			history.back();
		},

		choose_format(value) {
			this.options.format = value;
			const offered = this.prices_offered;
			if (!offered.includes(this.options.prices)) {
				this.options.prices = offered[0];
			}
		},

		get prices_offered() {
			return (
				{
					PDF: ['selling', 'none'],
					Shopify: ['selling', 'both'],
					Google: ['selling'],
					...(page.is_feed && {
						CSV: ['selling', 'none'],
						JSON: ['selling', 'none'],
					}),
				}[this.options.format] ?? ['selling', 'cost', 'both', 'none']
			);
		},

		async draw() {
			if (this.step !== 2 || page.is_feed) return;
			this.drawing = true;
			try {
				const drawn = await last_preview(() =>
					commera.reseller_catalogues.preview(
						this.title,
						this.chosen,
						this.options,
					),
				);
				if (!drawn) return;
				this.drawn = { ...drawn, format: this.options.format };
				this.error = '';
			} catch (error) {
				this.error = error.message;
			}
			this.drawing = false;
		},

		draw_page(box, which) {
			if (this.drawn?.styles) {
				draw_sheet(box, this.drawn.styles, this.drawn.pages[which] ?? '');
			}
		},

		draw_cover(box, kind) {
			if (this.drawn?.styles) {
				draw_sheet(box, this.drawn.styles, this.drawn.covers[kind]);
			}
		},

		async make() {
			await save_change_and_leave(this, async () => {
				const api = commera.reseller_catalogues;
				if (!page.is_feed) {
					await api.make(this.title, this.chosen, this.options);
					location.assign(page.home);
					return;
				}
				const made = await api.make_feed(this.title, this.chosen, this.options);
				this.address = made.address;
				this.busy = false;
				globalThis.scrollTo({ top: 0 });
			});
		},

		async copy_address() {
			this.copied = await copy_text(this.address, this.$refs.address);
		},
	};
}

// ---- The list, and the link of one catalogue ------------------------------------------------------------------------------

function catalogue_list(rows) {
	return {
		rows,
		menu: '', // the catalogue whose « … » is open
		deleting: null,
		busy: false,
		error: '',
		sharing: null,

		init() {
			this.watch = watch_making(
				() => this.load(),
				() => this.rows.some((row) => row.working),
			);
			this.watch();
		},

		async load() {
			this.rows = await commera.reseller_catalogues.get_catalogues();
		},

		file_of(row) {
			return `/account/catalogues/${row.name}/file?save=1`;
		},

		face_of(row) {
			return row.ready && row.format === 'PDF'
				? `/account/catalogues/${row.name}/cover`
				: '';
		},

		async change(work) {
			this.menu = '';
			await save_change(this, async () => {
				await work();
				await this.load();
				this.watch();
			});
		},

		async make_again(row) {
			await this.change(() => commera.reseller_catalogues.make_again(row.name));
			if (!this.error) globalThis.scrollTo({ top: 0, behavior: 'smooth' });
		},

		async delete_it() {
			const { name } = this.deleting;
			await this.change(() =>
				commera.reseller_catalogues.delete_catalogue(name),
			);
			this.deleting = null;
		},

		share(row) {
			this.sharing = row;
			this.$dispatch('share-catalogue', row);
		},
	};
}

function catalogue_share({ default_days, max_message }) {
	return {
		...form_state(),
		opened: false,
		row: null,
		link: null,
		days: default_days,
		asking: '', // 'renew' or 'close': what the reseller is asked to confirm
		copied: false,
		to: '',
		message: '',
		sent_to: '',
		max_message,

		async open(row) {
			this.row = row;
			this.link = null;
			this.asking = '';
			this.copied = false;
			this.sent_to = '';
			this.error = '';
			this.days = default_days;
			this.opened = true;
			await this.act(() => commera.reseller_catalogues.get_link(row.name));
		},

		close() {
			this.opened = false;
			this.$dispatch('catalogue-shared');
		},

		// Each action answers with the link as it is now.
		async act(work, action = true) {
			await save_change(
				this,
				async () => {
					this.link = await work();
					this.days = this.link.days;
					this.asking = '';
				},
				action,
			);
		},

		open_link() {
			return this.act(
				() =>
					commera.reseller_catalogues.open_link(this.row.name, {
						days: this.days,
					}),
				'open',
			);
		},

		choose_days(days) {
			this.days = days;
			if (this.link?.alive) this.open_link();
		},

		renew() {
			this.copied = false;
			return this.act(
				() =>
					commera.reseller_catalogues.open_link(this.row.name, {
						days: this.days,
						renew: true,
					}),
				'renew',
			);
		},

		close_link() {
			return this.act(
				() => commera.reseller_catalogues.close_link(this.row.name),
				'close',
			);
		},

		async copy() {
			this.copied = await copy_text(this.link.address, this.$refs.address);
		},

		async send() {
			const to = this.to.trim();
			this.sent_to = '';
			await this.act(
				() =>
					commera.reseller_catalogues.send(this.row.name, {
						to,
						message: this.message,
					}),
				'send',
			);
			if (this.error) return;
			this.sent_to = to;
			this.to = '';
		},
	};
}

// ---- The feeds ------------------------------------------------------------------------------------------------------------

function catalogue_feeds(rows) {
	return {
		rows,
		menu: '',
		busy: false,
		error: '',
		asking: null, // { name, what }: 'address' or 'delete'
		given: { name: '', address: '' }, // the new address, told once
		copied: false,

		init() {
			this.watch = watch_making(
				() => this.load(),
				() => this.rows.some((row) => row.refreshing),
			);
			this.watch();
			// An address is in memory only: leaving the page forgets it.
			globalThis.addEventListener('pagehide', () => this.forget_address());
		},

		async load() {
			this.rows = await commera.reseller_catalogues.get_feeds();
		},

		is_asking(row, what) {
			return this.asking?.name === row.name && this.asking.what === what;
		},

		ask(row, what) {
			this.menu = '';
			this.error = '';
			this.asking = { name: row.name, what };
		},

		async change(row, work) {
			this.menu = '';
			await save_change(
				this,
				async () => {
					await work();
					await this.load();
					this.watch();
					this.asking = null;
				},
				row.name,
			);
		},

		refresh(row) {
			return this.change(row, () =>
				commera.reseller_catalogues.refresh_feed(row.name),
			);
		},

		delete_it(row) {
			return this.change(row, () =>
				commera.reseller_catalogues.delete_feed(row.name),
			);
		},

		change_address(row) {
			return this.change(row, async () => {
				this.given = await commera.reseller_catalogues.change_feed_address(
					row.name,
				);
				this.copied = false;
			});
		},

		async copy() {
			this.copied = await copy_text(
				this.given.address,
				document.getElementById(`feed-address-${this.given.name}`),
			);
		},

		forget_address() {
			this.given = { name: '', address: '' };
		},
	};
}

document.addEventListener('alpine:init', () => {
	Alpine.data('catalogue_example', catalogue_example);
	Alpine.data('catalogue_brand', catalogue_brand);
	Alpine.data('catalogue_margins', catalogue_margins);
	Alpine.data('catalogue_maker', catalogue_maker);
	Alpine.data('catalogue_list', catalogue_list);
	Alpine.data('catalogue_share', catalogue_share);
	Alpine.data('catalogue_feeds', catalogue_feeds);
});
