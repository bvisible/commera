//// Neoffice — added file (no upstream equivalent).
// The parts of the Settings tab, drawn as chips under the shop's tabs (design board 07c, readme §6.19). The first ones are the
// board's own; every other settings screen of the product (pickup, stock, checkout, wholesale, plugins, webhooks…) stays one
// click away under the last chip, so nothing that was in the old settings window is lost.
import { SETTINGS_NAV_GROUPS, SETTINGS_TABS } from './settings'

const CHIP_ORDER = ['shops', 'general', 'wholesale', 'payments', 'shipping', 'taxes', 'markets', 'languages', 'emails', 'advanced']

export function settingsChips() {
  const byValue = new Map(SETTINGS_TABS.map((tab) => [tab.value, tab]))
  const chips = CHIP_ORDER.map((value) => byValue.get(value)).filter(Boolean)
  const moreGroups = SETTINGS_NAV_GROUPS.map((group) => ({
    group: group.label ?? '',
    tabs: group.tabs.filter((tab) => !CHIP_ORDER.includes(tab.value)),
  })).filter((group) => group.tabs.length)
  return { chips, moreGroups }
}
