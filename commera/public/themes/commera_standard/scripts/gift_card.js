//// Neoffice — added file (no upstream equivalent)
// The gift card in the pages of the shop. Where it is sold, the card answers to its amount: the server draws every
// frame (commera_loyalty/card_art.py), this goes from one to the next. Once bought, its code is copied or sent on.

const DRAWING_TIME = 520;
const TYPING_PAUSE = 250;
const DRAWN_NUMBER = /-?\d*\.?\d+/g;
const WRITTEN_FIGURE = /\d(?:[\d.,'’\s\u00a0\u202f]*\d)?/;

// Two frames hold the same shapes with other numbers: `share` of the way from one to the other.
function get_drawing_between(from, to, share) {
	const ends = to.match(DRAWN_NUMBER) ?? [];
	if (from.match(DRAWN_NUMBER)?.length !== ends.length) return to;
	let index = 0;
	return from.replace(DRAWN_NUMBER, (start) => {
		const end = ends[index++];
		return start === end
			? start
			: String(Number((+start + (end - start) * share).toFixed(2)));
	});
}

// Calls `draw` with a share from 0 to 1. A page in the background draws no frame: the timer still ends it.
function run_drawing(draw) {
	if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
		draw(1);
		return () => {};
	}
	const start = performance.now();
	let done = false;
	const finish = () => {
		if (done) return;
		done = true;
		draw(1);
	};
	const step = (now) => {
		if (done) return;
		const share = Math.max(now - start, 0) / DRAWING_TIME;
		if (share >= 1) return finish();
		draw(1 - (1 - share) ** 3);
		requestAnimationFrame(step);
	};
	requestAnimationFrame(step);
	setTimeout(finish, DRAWING_TIME + 120);
	return () => {
		done = true;
	};
}

// "1'250.50", "75,5" and "75.5" are amounts; anything else is none.
function read_amount(text) {
	const written = text.replace(/['’\s\u00a0\u202f]/g, '').replace(',', '.');
	return /^\d+(\.\d{1,2})?$/.test(written) ? Number(written) : null;
}

function gift_card_page(form, { frames, min, max }) {
	const start_adding = form.add_to_cart;
	let shown = frames[0];
	let stop = () => {};
	let typing;

	return extend_component(form, {
		typed: '',
		refused: false,

		// One drawing and no gallery: the page of a product moves its rail when the window crosses a phone's width.
		scroll_rail_to_image() {},

		get bar_note() {
			return '';
		},

		// No price beside an amount the shop has just refused.
		get price() {
			return (!this.refused && this.gift_amount) || null;
		},

		choose(amount) {
			clearTimeout(typing);
			this.typed = '';
			this.refused = false;
			this.gift_custom = false;
			this.gift_amount = amount;
			this.show(frames.find((frame) => frame.amount === amount));
		},

		is_chosen(amount) {
			return !this.typed && this.gift_amount === amount;
		},

		get typed_amount() {
			const amount = read_amount(this.typed);
			return amount !== null && amount >= min && amount <= max ? amount : null;
		},

		// The price follows each key; the card waits until the shopper stops, then asks for its drawing once.
		type() {
			clearTimeout(typing);
			this.refused = false;
			// An emptied field leaves no amount nobody sees: the page goes back to the one it opened on.
			if (!this.typed.trim() && this.gift_custom) {
				this.choose(frames[0].amount);
				return;
			}
			const amount = this.typed_amount;
			if (amount === null) return;
			this.gift_custom = true;
			this.gift_amount = amount;
			typing = setTimeout(() => this.ask_for_frame(amount), TYPING_PAUSE);
		},

		leave_typed() {
			this.refused = Boolean(this.typed.trim()) && this.typed_amount === null;
		},

		async ask_for_frame(amount) {
			const known = frames.find((frame) => frame.amount === amount);
			try {
				const frame =
					known ?? (await commera.gift_card.get_frame(amount, form.currency));
				if (this.gift_amount === amount) this.show(frame);
			} catch {
				// The drawing stays as it was: the price beside it is the one that counts.
			}
		},

		show(frame) {
			const card = this.$root.querySelector('[data-gift-card] svg');
			if (!card || !frame || frame === shown) return;
			stop();
			const from = shown;
			const drawing = card.querySelector('[data-drawing]');
			const words = card.querySelector('[data-words]');
			words.innerHTML = frame.words;
			card.setAttribute('aria-label', frame.title);
			const figure = words.querySelector('[data-figure]');
			stop = run_drawing((share) => {
				shown =
					share === 1
						? frame
						: {
								amount: Math.round(from.amount + (frame.amount - from.amount) * share),
								drawing: get_drawing_between(from.drawing, frame.drawing, share),
						  };
				if (from.drawing !== frame.drawing) drawing.innerHTML = shown.drawing;
				if (share === 1) words.innerHTML = frame.words;
				else if (figure)
					figure.textContent = commera.format
						.money_text(shown.amount, form.currency)
						.match(WRITTEN_FIGURE)[0];
			});
		},

		async add_to_cart() {
			this.refused = this.typed.trim()
				? this.typed_amount === null
				: !this.gift_amount;
			if (this.refused) {
				this.$refs.other_amount?.focus();
				return;
			}
			await start_adding.call(this);
		},
	});
}

// The buttons of a card its buyer holds (components/macros/gift_card.html).
function gift_card_actions() {
	let resting;

	return {
		copied: false,

		async copy(code) {
			try {
				await navigator.clipboard.writeText(code);
			} catch {
				// Refused by the browser: the code is selected, the shopper copies it himself.
				getSelection().selectAllChildren(this.$root.querySelector('[data-code]'));
				return;
			}
			this.copied = true;
			clearTimeout(resting);
			resting = setTimeout(() => (this.copied = false), 2000);
		},

		// His phone's own way of sending when there is one, else a message in his mail.
		async forward({ subject, text }) {
			if (!navigator.share) {
				const query = [
					['subject', subject],
					['body', text],
				].map(([name, value]) => `${name}=${encodeURIComponent(value)}`);
				globalThis.location.href = `mailto:?${query.join('&')}`;
				return;
			}
			try {
				await navigator.share({ title: subject, text });
			} catch {
				// Closed without sending: nothing to say.
			}
		},
	};
}
