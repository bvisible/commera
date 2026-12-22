import { markRaw } from 'vue'
import FlowIcon from '../components/FlowIcon.vue'
import NoraIcon from '../components/NoraIcon.vue' //// Neoffice — Nora's orb
import { canUseFlow, canUseNora, isAdmin } from '../data/boot'
import { NORA_NAME, openNora } from '../data/nora' //// Neoffice
import { __ } from '../data/translation'
import { CORE_SECTIONS } from './navItems'
import { pluginNavItems } from './plugins'
import { search } from './search'

const ITEM = {
  search: {
    label: __('Search'),
    icon: 'lucide-search',
    shortcut: 'Mod+K',
    onClick: () => (search.open = true),
  },
  flow: {
    label: __('Flow'),
    icon: markRaw(FlowIcon),
    shortcut: 'Mod+I',
    onClick: () => window.flow?.toggle(),
  },
  //// Neoffice — Flow exists on Frappe 16 only: Nora opens her Quick Chat in its place.
  //// `nora: true` marks her row: the chrome draws her orb button itself, so her row is not one of the menu's.
  nora: {
    label: NORA_NAME,
    icon: markRaw(NoraIcon),
    shortcut: 'Mod+I',
    nora: true,
    onClick: () => openNora(),
  },
}

const [primary, ...groupedSections] = CORE_SECTIONS
const [home, ...dailyItems] = primary.items
//// Neoffice — one assistant entry, never two: Nora where she is available, else Flow where upstream's flag says so.
const assistantItems = canUseNora ? [ITEM.nora] : canUseFlow ? [ITEM.flow] : []
const coreSections = [
  { ...primary, items: [home, ITEM.search, ...assistantItems, ...dailyItems] },
  ...groupedSections,
]

const pluginItems = pluginNavItems()

// Installed plugins sit in their own section after the core ones, which only shows when it has rows.
const pluginSections = pluginItems.length ? [{ id: 'plugins', label: __('Plugins'), items: pluginItems }] : []

export const sections = isAdmin ? [...coreSections, ...pluginSections] : pluginSections

// SidebarItem only infers active state from an exact route match, so a detail
// route (/products/p-2) would leave its section unlit. Resolve it here instead:
// the longest destination the current path sits under wins, which keeps
// /analytics/inventory on the report rather than on Analytics itself.
// Tools reached from a section, not listed in it, still belong to that section
// as far as the sidebar is concerned.
const ALIASES = {
  '/pricing': '/products',
  '/inventory/adjustments': '/inventory',
}

function flatten(items) {
  return items.flatMap((item) => [item, ...(item.children ?? [])])
}

export function activeNavTarget(path, groups = sections) {
  path = ALIASES[path] ?? path
  const targets = groups.flatMap((group) => flatten(group.items).map((item) => item.to)).filter(Boolean)
  return targets
    .filter((to) => (to === '/' ? path === '/' : path === to || path.startsWith(`${to}/`)))
    .sort((a, b) => b.length - a.length)[0]
}

// The product this dashboard is; the store it manages is named in Settings.
export const productName = 'Commera'
