# //// Neoffice — added file (no upstream equivalent)
"""Our patches are listed in neoffice_patches.txt, so that patches.txt stays upstream's. Frappe reads both through the
list `dormant.install` gives it: upstream's first, less those that do not run here, then ours."""

import frappe

# Upstream's patches left out: we do not have their file (NEOFFICE_FORK_MARKERS.md), or what they fill is not here.
NOT_RUN_HERE = frozenset(
	{
		# It upgrades a flow of Frappe's automation engine: the reminder of a wholesale quote is a Quest workflow here.
		"commera.patches.narrow_wholesale_quote_reminders",
		# It lets upstream's Insights dashboards read two tables: the reports are the dashboard's own screens here.
		"commera.patches.grant_commera_admin_dashboard_reads",
		# It fills the table of collections upstream gives the Item: ours holds nothing of the shop (item_fields.py).
		"commera.patches.add_products_to_their_collection",
		# Upstream's gift card is off (gift_cards/settings.py): its doctypes are not installed, its settings and the Item have
		# none of the fields these two read, and the second would stop the migrate.
		"commera.patches.grant_commera_admin_gift_card_permissions",
		"commera.patches.remove_tax_from_gift_card_products",
		# It adds an expense account for the charge of cash on delivery, which no shop offers here (neo_core.py).
		"commera.patches.add_missing_cod_charge_account",
		# They offer skills in the picker of Frappe's assistant, Flow: the only assistant here is Nora.
		"commera.patches.enable_custom_plugins_flow_skill",
		"commera.patches.enable_merchant_flow_skills",
		"commera.patches.enable_customers_and_reports_flow_skill",
	}
)

# What a site where the shop sleeps runs all the same: it touches no data, only the module its doctypes are filed under.
RUN_ASLEEP = frozenset({"commera.patches.merge_ecommerce_module_into_commera"})


def with_ours(upstream: list[str], patch_type=None) -> list[str]:
	"""The patches of Commera for one moment of a migrate, or for both when no `patch_type` is given."""
	from frappe.modules.patch_handler import parse_as_configfile

	ours = parse_as_configfile(frappe.get_app_path("commera", "neoffice_patches.txt"), patch_type)
	return [patch for patch in upstream if patch.split()[0] not in NOT_RUN_HERE] + ours
