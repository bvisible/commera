//// Neoffice — added file (no upstream equivalent). "Payment received" on the request of a transfer order:
//// ERPNext's own "Set as Paid" fails while the order is On Hold (commera_b2b/offline.py settle).
frappe.ui.form.on("Payment Request", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1 || frm.doc.status === "Paid") return;
		if (frm.doc.reference_doctype !== "Sales Order" || frm.doc.payment_gateway) return;

		frappe.db
			.get_value("Sales Order", frm.doc.reference_name, "custom_ecommerce_payment_mode")
			.then(({ message }) => {
				if (message?.custom_ecommerce_payment_mode !== "Transfer Before Shipping") return;
				// The old shop, while still installed, has drawn the same button: it asks nothing of the discount.
				frm.remove_custom_button(__("Payment received"));
				frm.add_custom_button(__("Payment received"), () => {
					frappe
						.call({
							method: "commera.commera_b2b.offline.read_request",
							args: { payment_request: frm.doc.name },
							type: "GET",
						})
						.then(({ message }) => ask_what_arrived(frm, message));
				}).addClass("btn-primary");
			});
	},
});

// While a discount for an early payment runs, the buyer may have sent either amount: one button each.
function ask_what_arrived(frm, { due, currency, early_discount: offer }) {
	const whole = format_currency(due, currency);
	if (!offer) {
		frappe.confirm(__("Book {0} as received, and raise the invoice?", [whole]), () => settle(frm));
		return;
	}
	const less = format_currency(offer.amount, currency);
	const until = frappe.datetime.str_to_user(offer.until);
	const says =
		frappe.utils.escape_html(offer.refused || "") ||
		__("With the discount, {0} settles this order until {1}. Otherwise it owes {2}.", [less, until, whole]);
	const dialog = new frappe.ui.Dialog({
		title: __("How much arrived?"),
		size: "small",
		fields: [
			{
				fieldtype: "HTML",
				options: `<p>${says}</p>`,
			},
		],
		primary_action_label: __("Received {0}", [whole]),
		primary_action: () => book(due),
		...(offer.refused
			? {}
			: {
					secondary_action_label: __("Received {0}", [less]),
					secondary_action: () => book(offer.amount),
			  }),
	});
	const book = (amount) => {
		dialog.hide();
		settle(frm, amount);
	};
	dialog.show();
}

function settle(frm, amount) {
	return frappe
		.call({
			method: "commera.commera_b2b.offline.settle",
			args: { payment_request: frm.doc.name, ...(amount ? { amount } : {}) },
			freeze: true,
			freeze_message: __("Booking the payment…"),
		})
		.then(() => {
			frappe.show_alert({ message: __("Payment booked"), indicator: "green" });
			frm.reload_doc();
		});
}
