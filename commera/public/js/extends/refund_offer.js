//// Neoffice — added file (no upstream equivalent). Refund at the desk once a part of the order came back
//// (orders/refund_offer.py): the price of that part, and all the money only when it is ticked. Frappe runs the scripts of a
//// form together: sales_order.js calls this one, which gives the amount back through it.
function offer_what_came_back(frm, r) {
	const money = (amount) => format_currency(amount, r.currency, r.precision);
	const waits =
		r.waits &&
		frappe.utils.escape_html(
			`${__('{0} can still be given back.', [
				money(r.refundable_amount - r.came_back),
			])} ${r.waits}`,
		);
	if (waits && !r.came_back) {
		frappe.msgprint({
			title: __('Refund this order'),
			message: waits,
			indicator: 'orange',
		});
		return;
	}
	const begun = r.amount_refunded || !r.came_back;
	const at_most = () =>
		dialog.get_value('whole') ? r.refundable_amount : r.came_back;
	const dialog = new frappe.ui.Dialog({
		title: __('Refund this order'),
		fields: [
			{
				fieldname: 'amount',
				label: __('Refund Amount'),
				fieldtype: 'Currency',
				options: r.currency,
				precision: r.precision,
				default: r.came_back,
				read_only: r.came_back ? 0 : 1,
				description: r.came_back
					? __('The price of what came back, or the discount you gave.')
					: '',
			},
			...(waits
				? [{ fieldtype: 'HTML', options: `<p class="text-muted">${waits}</p>` }]
				: [
						{
							fieldname: 'whole',
							label: begun
								? __('All the rest of the order: {0}', [
										money(r.refundable_amount),
								  ])
								: __('The whole order: {0}', [money(r.refundable_amount)]),
							fieldtype: 'Check',
							description: __(
								'The customer keeps what did not come back, and is refunded for it too.',
							),
							change: () => {
								const whole = dialog.get_value('whole');
								dialog.set_df_property(
									'amount',
									'read_only',
									whole || !r.came_back ? 1 : 0,
								);
								dialog.set_value('amount', at_most());
							},
						},
				  ]),
		],
		primary_action_label: __('Proceed with Refund'),
		primary_action({ amount }) {
			if (!(amount > 0 && amount <= at_most())) {
				frappe.msgprint(
					__('Refund amount must be between 0 and {0}.', [money(at_most())]),
				);
				return;
			}
			dialog.hide();
			confirm_and_process_refund(frm, amount, r);
		},
	});
	dialog.show();
}

// The provider gave money back without saying how much: who read it there writes it, nothing is sent.
function ask_how_much_went_back(frm, r) {
	const dialog = new frappe.ui.Dialog({
		title: __('Refund already made'),
		fields: [
			{
				fieldtype: 'HTML',
				options: [
					r.warning,
					__(
						'{0} gave money back to the customer without saying how much. Read the amount there and write it here: nothing is sent.',
						[__(r.sent_by)],
					),
				]
					.filter(Boolean)
					.map((text) => `<p>${frappe.utils.escape_html(text)}</p>`)
					.join(''),
			},
			{
				fieldname: 'amount',
				label: __('Amount given back'),
				fieldtype: 'Currency',
				options: r.currency,
				precision: r.precision,
				description: __('{0} at most.', [
					format_currency(r.refundable_amount, r.currency, r.precision),
				]),
				reqd: 1,
			},
		],
		primary_action_label: __('Write it in the books'),
		primary_action({ amount }) {
			dialog.hide();
			write_refund(frm, amount, r);
		},
	});
	dialog.show();
}
