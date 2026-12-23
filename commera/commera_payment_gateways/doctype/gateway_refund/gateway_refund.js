//// Neoffice — added file (no upstream equivalent). A refund the provider never answered holds its amount: who looked at the
//// provider says here whether the money left (gateway_refund.py, say_what_became_of_it).

frappe.ui.form.on("Gateway Refund", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.status !== "Pending" || frm.doc.refund_id || !frm.perm[0]?.write) return;
		frm.set_intro(
			__("The provider gave no clear answer. Look there whether this money was sent, then say it here."),
			"orange"
		);
		const say = (label, question, left) =>
			frm.add_custom_button(label, () =>
				frappe.confirm(question, async () => {
					await frm.call("say_what_became_of_it", { left });
					frm.reload_doc();
				})
			);
		say(__("The money was sent"), __("Does the provider show this refund as sent to the customer?"), 1);
		say(
			__("Nothing was sent"),
			__("Does the provider show no refund of this amount? It can then be asked again."),
			0
		);
	},
});
