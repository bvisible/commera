// //// Neoffice — added file (no upstream equivalent).
// The dashboard's own navigation (`sections` of ia/nav.js, the one the sidebar and the phone's tabs read), turned into the
// menu the shared Neoffice chrome draws (NeoCockpit `contextNav`: sections of flat rows, each with a lucide icon name).
// Derived, never restated: a section or a page upstream adds to nav.js reaches the cockpit by itself, where the LMS declares
// its menu by hand to keep a learner away from a back office. Here every reader is already someone who runs the store.

// The cockpit draws a lucide icon it knows by name (`lucideIconMap` of the frappe-sidebar-react repository) and a circle
// for any other: each destination of the dashboard takes the nearest one it has.
const ICON_OF = {
  '/': 'home',
  '/orders': 'shopping-bag',
  '/quotes': 'file-pen',
  '/customers': 'users',
  '/discounts': 'tag',
  '/automations': 'network', // one box that leads to two, as upstream draws it
  '/analytics/revenue': 'trending-up',
  '/analytics/inventory': 'warehouse',
  '/analytics/storefront': 'store',
  '/products': 'package',
  '/inventory': 'archive',
  '/categories': 'layout-grid',
  '/collections': 'gallery-vertical-end',
  '/attributes': 'sliders-horizontal',
  '/gift-cards': 'ticket', // //// Neoffice — the chrome has no gift
  '/storefront/theme': 'sparkles',
  '/storefront/site/menus': 'signpost', // //// Neoffice — the site editor
  '/storefront/site/pages': 'file-text', // //// Neoffice — the site editor
  '/storefront/translations': 'globe',
  '/reviews': 'star',
  '/questions': 'message-circle', // //// Neoffice
}
const FALLBACK_ICON = 'lucide-circle'

// The row of an application wears its logo in upstream's sidebar, a component the chrome cannot draw: a circle stood there.
const ICON_OF_APP = { crm: 'contact', helpdesk: 'headset' }
const APP_ICON = 'lucide-package-plus'
// What ia/plugins.js gives an application that has neither an icon nor a logo; the chrome does not know it.
const UPSTREAM_APP_ICON = 'lucide-blocks'

export function cockpitIcon(item) {
  if (item.to && ICON_OF[item.to]) return `lucide-${ICON_OF[item.to]}`
  if (ICON_OF_APP[item.app]) return `lucide-${ICON_OF_APP[item.app]}`
  // A plugin names its icon the frappe-ui way, `lucide-<name>`; a component (the Flow mark) is not a name the chrome can draw.
  if (typeof item.icon === 'string' && item.icon.startsWith('lucide-') && item.icon !== UPSTREAM_APP_ICON) return item.icon
  return item.app ? APP_ICON : FALLBACK_ICON
}

// The search row is the chrome's own search bar here (`onSearch` opens the dashboard's palette), so it is not repeated.
const isSearchRow = (item) => !item.to && item.shortcut === 'Mod+K'

// Nora is the chrome's own orb button here (her icon is the orb, which a row of the chrome cannot draw): no second row.
const isNoraRow = (item) => item.nora === true

function row(item, { activeTarget, go }) {
  return {
    label: item.label,
    icon: cockpitIcon(item),
    active: Boolean(item.to) && item.to === activeTarget,
    // A row with a destination routes; a row without one is an action the dashboard runs (Flow, a plugin's own).
    onClick: item.to ? () => go(item.to) : () => item.onClick?.(),
  }
}

/**
 * @param {Array} sections `sections` of ia/nav.js: [{ id, label?, items: [{ label, icon, to?, onClick?, children? }] }]
 * @param {{ activeTarget?: string, go: (path: string) => void }} context `activeTarget` is `activeNavTarget(route.path)`.
 * @returns {Array} [{ label?, items: [{ label, icon, active, onClick }] }], empty sections left out.
 *
 * A parent row with children (Analytics) is a disclosure upstream and a section of its own here: the chrome has no
 * second level, so its reports are the rows of a section that carries the parent's name, right after the section it sat in.
 */
export function cockpitSections(sections, context) {
  const out = []
  for (const section of sections) {
    const own = { label: section.label, items: [] }
    const after = []
    for (const item of section.items) {
      if (isSearchRow(item) || isNoraRow(item)) continue
      if (item.children) {
        after.push({ label: item.label, items: item.children.map((child) => row(child, context)) })
      } else {
        own.items.push(row(item, context))
      }
    }
    out.push(own, ...after)
  }
  return out.filter((section) => section.items.length)
}
