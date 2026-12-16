//// Neoffice — added file (no upstream equivalent). "Payment received" on the request of a transfer order:
//// ERPNext's own "Set as Paid" fails while the order is On Hold (commera_b2b/offline.py settle).
frappe.ui.form.on("Payment Request", {
	refresh(frm) {
		// The webshop, while still installed, draws the same button and does the same thing.
		if (frappe.boot.versions && frappe.boot.versions.webshop) return;
		if (frm.doc.docstatus !== 1 || frm.doc.status === "Paid") return;
		if (frm.doc.reference_doctype !== "Sales Order" || frm.doc.payment_gateway) return;

		frappe.db
			.get_value("Sales Order", frm.doc.reference_name, "custom_ecommerce_payment_mode")
			.then(({ message }) => {
				if (message?.custom_ecommerce_payment_mode !== "Transfer Before Shipping") return;
				frm.add_custom_button(__("Payment received"), () => {
					frappe.confirm(__("Book this payment and raise the invoice?"), () => {
						frappe
							.call({
								method: "commera.commera_b2b.offline.settle",
								args: { payment_request: frm.doc.name },
								freeze: true,
								freeze_message: __("Booking the payment…"),
							})
							.then(() => {
								frappe.show_alert({ message: __("Payment booked"), indicator: "green" });
								frm.reload_doc();
							});
					});
				}).addClass("btn-primary");
			});
	},
});
