//// Neoffice — added file (no upstream equivalent)
// The question a visitor asks about the product (components/product_questions.html): one form, in a panel at the side,
// at the foot of the screen on a phone. The row and the button of the page open it with `open-question`.

const NOTHING_CHOSEN = { id: '', title: '', price: null };

function product_question({ product, person }) {
	let sender = null;

	return {
		opened: false,
		busy: false,
		sent: false,
		sent_to: '',
		error: '',
		choice: { ...NOTHING_CHOSEN, price: product.price },
		form: {
			question: '',
			full_name: person.full_name,
			email: person.email,
			phone: '',
		},

		// The size chosen on the page is the one the question is about.
		open(variant) {
			this.choice = variant
				? { id: variant.id, title: variant.title, price: variant.price }
				: { ...NOTHING_CHOSEN, price: product.price };
			this.error = '';
			if (this.sent) this.form.question = '';
			this.sent = false;
			this.opened = true;
			sender ??= commera.questions.open(this.$refs.form);
		},

		close() {
			this.opened = false;
		},

		get about() {
			const price =
				this.choice.price == null
					? ''
					: commera.format.money_text(this.choice.price, product.currency);
			return [product.is_sized && this.choice.title, price]
				.filter(Boolean)
				.join(' · ');
		},

		async send() {
			if (this.busy || this.sent) return;
			this.busy = true;
			this.error = '';
			try {
				await sender.ask({
					product: product.id,
					item_code: this.choice.id,
					...this.form,
				});
				this.sent_to = this.form.email.trim();
				this.sent = true;
			} catch (error) {
				this.error = error.message;
			} finally {
				this.busy = false;
			}
		},
	};
}
