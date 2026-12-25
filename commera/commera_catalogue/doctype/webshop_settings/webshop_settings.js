//// Neoffice — added file (no upstream equivalent): the rest of this form is the webshop's (its hook `doctype_js`).
frappe.ui.form.on("Webshop Settings", {
	onload(frm) {
		const series = frm.doc.__onload?.quotation_series;
		if (series) frm.set_df_property("quotation_series", "options", series);
	},
});
