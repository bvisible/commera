frappe.ui.form.on('Sales Order', {
	async refresh(frm) {
		// Remove existing button to avoid duplication
		frm.clear_custom_buttons();
		if (frm.doc.docstatus === 0) {
			return;
		}

		const r = await get_refund_status(frm.doc.name);
		// //// Neoffice — money a provider may have given back that the books do not show: why Refund waits.
		if (r?.doubt && r.can_record_payment) {
			frm.set_intro(frappe.utils.escape_html(r.doubt), 'orange');
		}
		if (!r || !r.can_refund || !r.can_record_payment) {
			return;
		}

		frm.add_custom_button(__('Refund'), () => {
			// //// Neoffice — the provider already gave this money back: it is written down as it is, no amount to choose (refund_offer.js).
			if (r.ask_amount) {
				ask_how_much_went_back(frm, r);
				return;
			}
			if (r.sent_by) {
				confirm_and_process_refund(frm, r.refundable_amount, r);
				return;
			}
			// //// Neoffice — a part of the order came back: its price first, all the money if it is ticked (refund_offer.js).
			if ('came_back' in r) {
				offer_what_came_back(frm, r);
				return;
			}
			const d = new frappe.ui.Dialog({
				title: __('Refund Options'), // //// Neoffice — translated
				fields: [
					{
						fieldname: 'original_amount',
						label: !r.only_charges
							? __('Refund Original Amount') // //// Neoffice — translated
							: __('Refund Charges'), // //// Neoffice — translated
						fieldtype: 'Check',
						default: 1,
						read_only: 1,
					},
					...(!r.only_charges && frm.doc.total_taxes_and_charges
						? [
								{
									fieldname: 'refund_charges',
									label: __('Refund Charges'), // //// Neoffice — translated
									fieldtype: 'Check',
									default: 1,
									change: () => {
										const checked = d.get_value('refund_charges');
										const new_amount = checked
											? r.refundable_amount
											: frm.doc.net_total - r.amount_refunded;

										d.set_value('refund_amount', new_amount);
									},
								},
						  ]
						: []),
					{
						fieldname: 'refund_amount',
						label: __('Refund Amount'), // //// Neoffice — translated
						fieldtype: 'Currency',
						options: r.currency,
						precision: r.precision,
						default: r.refundable_amount ? r.refundable_amount : frm.doc.total,
						reqd: 1,
						change: () => {
							const value = d.get_value('refund_amount');
							const max = r.refundable_amount;
							if (value <= 0) {
								frappe.msgprint(
									__('Min refund amount should be greater than 0'),
								);
								if (!r.only_charges) {
									d.set_value('refund_charges', 0);
								}
								d.set_value('refund_amount', max);
							}
							if (value > max) {
								frappe.msgprint(__('Max refund amount is {0}', [max]));
								if (!r.only_charges) {
									d.set_value('refund_charges', 1);
								}

								d.set_value('refund_amount', max);
							}
						},
					},
				],
				primary_action_label: __('Proceed with Refund'), // //// Neoffice — translated
				primary_action(values) {
					const amount = values.refund_amount;
					const max = r.refundable_amount || frm.doc.grand_total;

					if (amount < 0 || amount > max) {
						frappe.msgprint(
							__('Refund amount must be between 0 and {0}.', [max]),
						);
						return;
					}

					d.hide();
					confirm_and_process_refund(frm, amount, r);
				},
			});

			d.show();
		});
	},
});

async function get_refund_status(order_id) {
	try {
		const res = await frappe.call({
			method: 'commera.api.admin.refunds.get_sales_order_refund_status',
			args: { order_id },
		});
		return res.message;
	} catch (err) {
		return;
	}
}

async function confirm_and_process_refund(frm, amount, review) {
	const displayed = format_currency(amount, review.currency, review.precision);
	// //// Neoffice — sent_by: see above
	const sent = review.sent_by && [
		review.warning,
		__('{0} already gave {1} back to the customer. This writes it in the books: nothing is sent.', [
			__(review.sent_by),
			displayed,
		]),
	];
	const message = sent
		? sent.filter(Boolean).map(frappe.utils.escape_html).join('<br><br>')
		: review.manual
		? __(
				'Have you already returned {0} to the customer? This only records the refund.',
				[displayed],
		  )
		: __('Refund {0} to the customer?', [displayed]);
	// //// Neoffice — upstream's call is a function of its own below: the window that asks for the amount makes it too.
	frappe.confirm(message, () => write_refund(frm, amount, review));
}

// //// Neoffice — see above
async function write_refund(frm, amount, review) {
	// //// Neoffice — upstream's call, unchanged
	const response = await frappe.call({
		method: 'commera.api.admin.refunds.create_order_refund',
		error: () => frm.reload_doc(),
		args: {
			order_id: frm.doc.name,
			amount: amount,
			expected_version: review.version,
		},
	});

	// //// Neoffice — still upstream's
	const payment_entry = response.message?.payment_entry;
	if (payment_entry) {
		frappe.msgprint(
			__(
				"Refund Payment Entry <a href='/app/payment-entry/{0}'>{1}</a> created",
				[payment_entry, payment_entry],
			),
		);
		frm.reload_doc();
	}
}
