//// Neoffice — added file (no upstream equivalent)
// What a buyer may ask for each item sent back, by its reason: the rules the drawer of an order's page draws.
import { money_text } from './format.js';

// `exchange` is 'choices' (another size), 'same' (the same item, new) or null; null before a reason is chosen.
export function get_return_offer(options, item_code, reason_name) {
	const { reasons = [], exchange = {} } = options;
	const reason = reasons.find(({ name }) => name === reason_name);
	if (!reason && reasons.length) return null;
	const goods = reason?.offers.includes('exchange')
		? exchange[item_code]
		: null;
	const choices = goods?.choices ?? [];
	const refunds = reason?.offers.includes('refund');
	// A buyer who pays the way back has goods in order: the same item again helps nobody who can have the money.
	const is_sound = reason?.paid_by === 'customer';
	const fits_better =
		is_sound && choices.some(({ state }) => state === 'in_stock');
	const is_replaced = goods?.same && !(is_sound && refunds);
	const kind = fits_better ? 'choices' : is_replaced ? 'same' : null;
	return {
		exchange: kind,
		refund: !kind || refunds,
		option: goods?.option ?? '',
		choices,
	};
}

// The drawer's state. `items`: what may still come back; the rest is get_return_options (commera/sdk/account.py).
export function make_return_form({ items = [], currency, ...options } = {}) {
	return {
		items,
		reasons: options.reasons ?? [],
		// One item only is the one meant.
		selected: items.length === 1 ? [items[0].item_code] : [],
		qtys: by_item(items, ({ max_qty }) => max_qty),
		answers: by_item(items, () => ({ reason: '', wish: '', choice: '' })),
		word: '',
		photos: [],
		// Nothing is said missing before the buyer tries to send.
		is_checked: false,

		choose_reason(item_code, reason) {
			this.answers[item_code] = { reason, wish: '', choice: '' };
		},

		choose_wish(item_code, wish) {
			const answer = this.answers[item_code];
			answer.wish = wish;
			if (wish === 'refund') answer.choice = '';
		},

		choose_item(item_code, choice) {
			Object.assign(this.answers[item_code], { wish: 'exchange', choice });
		},

		step_qty(item_code, delta) {
			const { max_qty } = items.find((item) => item.item_code === item_code);
			this.qtys[item_code] = Math.min(
				Math.max(this.qtys[item_code] + delta, 1),
				max_qty,
			);
		},

		get_offer(item_code) {
			return get_return_offer(
				options,
				item_code,
				this.answers[item_code].reason,
			);
		},

		// A single way out is not asked.
		get_wish(item_code) {
			const offer = this.get_offer(item_code);
			if (!offer) return '';
			if (!offer.exchange) return 'refund';
			return offer.refund ? this.answers[item_code].wish : 'exchange';
		},

		get_choice(item_code) {
			const { choice } = this.answers[item_code];
			return this.get_offer(item_code)?.choices.find(
				(offered) => offered.item_code === choice,
			);
		},

		get_problem(item_code) {
			if (!this.get_offer(item_code)) return 'reason';
			const wish = this.get_wish(item_code);
			if (!wish) return 'wish';
			const asks_choice =
				wish === 'exchange' && this.get_offer(item_code).exchange === 'choices';
			return asks_choice && !this.get_choice(item_code) ? 'choice' : '';
		},

		// Whether the form can leave; else the first answer missing takes the focus, in the `page` that draws it.
		check(page) {
			this.is_checked = true;
			if (this.selected.length && !this.selected.some((code) => this.get_problem(code))) return true;
			const missing = '[data-return-missing] input:enabled';
			page?.$nextTick(() => page.$root.querySelector(missing)?.focus());
			return false;
		},

		lacks(item_code, answer) {
			return this.is_checked && this.get_problem(item_code) === answer;
		},

		get lacks_items() {
			return this.is_checked && !this.selected.length;
		},

		// The items by who pays their way back: one parcel each.
		get ways() {
			const ways = { shop: [], customer: [] };
			for (const { item_code, title } of items) {
				if (!this.selected.includes(item_code)) continue;
				const reason = this.get_reason(item_code);
				const is_free = options.prepaid?.includes(item_code);
				if (reason) ways[is_free ? 'shop' : reason.paid_by].push(title);
			}
			return ways;
		},

		get has_two_ways() {
			return this.ways.shop.length > 0 && this.ways.customer.length > 0;
		},

		// The shop pays when something is wrong with the goods: a picture then helps it answer.
		get wants_photos() {
			return this.selected.some((code) => this.get_reason(code)?.paid_by === 'shop');
		},

		get_reason(item_code) {
			const { reason } = this.answers[item_code];
			return this.reasons.find(({ name }) => name === reason);
		},

		// "Size M": the name of the choice is known where the page has other sizes.
		get_size_text({ item_code, size }) {
			const option = options.exchange?.[item_code]?.option;
			return option ? `${option} ${size}` : size;
		},

		// `words`: "{0} by {1}", the amount and how it goes back.
		get_refund_text(item_code, words) {
			const item = items.find((one) => one.item_code === item_code);
			const unit =
				options.refunds?.[item_code] ?? item.refund_per_unit ?? item.rate;
			const amount = money_text(
				round_to_coin(Number(unit) * this.qtys[item_code], options.coin),
				currency,
			);
			return options.refund_method
				? fill(words, amount, options.refund_method)
				: amount;
		},

		// The size chosen, then those sold out: "L: in stock, at the same price. XL: sold out."
		get_stock_text(item_code, { inStock, soldOut }) {
			const choice = this.get_choice(item_code);
			const gone = (this.get_offer(item_code)?.choices ?? [])
				.filter(({ state }) => state === 'sold_out')
				.map(({ label }) => label);
			return [
				choice && fill(inStock, choice.label),
				gone.length && fill(soldOut, gone.join(', ')),
			]
				.filter(Boolean)
				.join(' ');
		},

		// "Choose your size": the option's name is a word of the sentence; German keeps the capital of a noun.
		get_choice_text(item_code, words, language = '') {
			const option = this.get_offer(item_code)?.option ?? '';
			const keeps_capital = language.startsWith('de');
			return fill(
				words,
				keeps_capital
					? option
					: option.charAt(0).toLocaleLowerCase(language || undefined) +
					  option.slice(1),
			);
		},

		get_request() {
			return {
				items: this.selected.map((item_code) => {
					const wish = this.get_wish(item_code);
					return {
						item_code,
						qty: this.qtys[item_code],
						reason: this.answers[item_code].reason,
						wish,
						// The item's own code asks for the same one, new.
						...(wish === 'exchange' && {
							exchange_item: this.get_choice(item_code)?.item_code ?? item_code,
						}),
					};
				}),
				more: {
					word: this.word.trim(),
					photos: this.wants_photos ? [...this.photos] : [],
				},
			};
		},

		// Whether `?return=1&item=SKU` asks for the drawer. The address forgets it: a page read again stays closed.
		open_from(location, history) {
			const address = new URL(location.href);
			const { searchParams } = address;
			if (searchParams.get('return') !== '1' || !items.length) return false;
			const wanted = searchParams
				.getAll('item')
				.filter((item_code) => Object.hasOwn(this.answers, item_code));
			if (wanted.length) this.selected = wanted;
			searchParams.delete('return');
			searchParams.delete('item');
			history.replaceState(history.state, '', address.href);
			return true;
		},
	};
}

function by_item(items, read) {
	return Object.fromEntries(items.map((item) => [item.item_code, read(item)]));
}

// As the ERP rounds a total (orders/exchanges.py, round_to_the_coin): to the cent, then to the coin, a half going down.
function round_to_coin(amount, coin) {
	const cents = Math.round(amount * 100) / 100;
	return coin ? Math.ceil(cents / coin - 0.5 - 1e-6) * coin : cents;
}

// A function: "$" in an amount means something to String.replace.
function fill(words, ...values) {
	return words.replace(/\{(\d)\}/g, (_placeholder, index) => values[index]);
}
