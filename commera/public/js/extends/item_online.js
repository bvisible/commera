//// Neoffice — added file (no upstream equivalent). The Item form's one button towards the shop, while Commera is on:
//// « Publish in Website », or « View Website Item » once the item has one. The webshop's own button steps aside
//// (webshop/public/js/override/item.js reads the flag below); where Commera sleeps this file is not served.
frappe.provide('commera');
commera.puts_items_online = true;

frappe.ui.form.on('Item', {
	refresh(frm) {
		if (frm.is_new()) return;

		// The shop's screen of the product for who may open it, else the Website Item in the ERP.
		const open_in_shop = ({ product, website_item }) => {
			if (product) window.location.assign(`/commera/products/${encodeURIComponent(product)}`);
			else if (website_item) frappe.set_route('Form', 'Website Item', website_item);
			else frappe.msgprint(__('Website Item not found'));
		};

		if (frm.doc.published_in_website) {
			frm.add_custom_button(__('View Website Item'), async () => {
				open_in_shop(
					await frappe.xcall('commera.api.admin.put_online.get_shop_place', { item_code: frm.doc.name }),
				);
			});
			return;
		}

		// For who may publish: the server refuses the others.
		if (!frappe.model.can_create('Website Item')) return;

		// Frozen while the server answers: a second click would open or publish twice.
		const call_frozen = async (method, args) => {
			const { message } = await frappe.call({
				method: `commera.api.admin.put_online.${method}`,
				args,
				freeze: true,
				freeze_message: __('Creating Website Item...'),
			});
			return message;
		};

		const put_online = async (args) => {
			const place = await call_frozen('put_item_online', { item_code: frm.doc.name, ...args });
			if (!place) return;
			await frm.reload_doc();
			// A product kept offline says why in a message: leaving the page would take it away. The server says so: the
			// window itself is not up yet while it fades in.
			if (!place.has_message) open_in_shop(place);
		};

		// With several shops, which ones: all ticked is no restriction, so a shop opened later sells it too.
		const ask_sites = (sites) => {
			const dialog = new frappe.ui.Dialog({
				title: __('Publish on which sites?'),
				size: 'small',
				fields: [
					{
						fieldname: 'sites',
						fieldtype: 'MultiCheck',
						label: __('Sites'),
						columns: 1,
						options: sites.map(({ name, title, is_default }) => ({
							label: is_default ? `${title} (${__('default site')})` : title,
							value: name,
							checked: 1,
						})),
					},
				],
				primary_action_label: __('Publish'),
				primary_action({ sites: chosen = [] }) {
					if (!chosen.length) {
						frappe.msgprint(__('Select at least one site.'));
						return;
					}
					dialog.hide();
					put_online({ sites: chosen.length === sites.length ? [] : chosen });
				},
			});
			dialog.show();
		};

		frm.add_custom_button(__('Publish in Website'), async () => {
			// What goes online is the item as saved: a refused save leaves the form dirty, and nothing goes.
			if (frm.is_dirty()) await frm.save();
			if (frm.is_dirty()) return;
			const sites = await call_frozen('get_sites_to_choose');
			if (sites?.length) ask_sites(sites);
			else await put_online();
		});
	},
});
