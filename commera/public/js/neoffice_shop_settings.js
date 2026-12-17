//// Neoffice — added file (no upstream equivalent)
// The doors the gear of the website space opens into the shop's dashboard (commera.neoffice_settings): the theme's
// settings window loads this script, then calls the function the action names.
window.commera = window.commera || {};
Object.assign(window.commera, {
	// Where the filters sit and which ones show: the Advanced tab of the shop's settings.
	open_product_list_settings() {
		window.location.assign("/commera/settings/advanced");
	},
	// Products per row and the look of the lists: the shop themes, then a theme's page and its section.
	open_shop_themes() {
		window.location.assign("/commera/storefront/theme");
	},
});
