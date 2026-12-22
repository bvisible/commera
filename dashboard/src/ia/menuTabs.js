// //// Neoffice — added file (no upstream equivalent).
// The shop is an entry of Neoffice's menu (« Boutique »): its tabs unfold under that entry, the choice « Affichage → Onglets »
// being the one the reader made in the desk. The chrome knows no more than `window.neoffice_tabs` (the desk's theme gives the
// same object, public/js/menu_tabs.js): the choice, the list of the entry, and how a tab opens. Pure of Vue: the caller says
// which tabs there are, which one is in front, how to open one and how to keep the choice. Its style (menuTabs.css) is
// imported by the component that installs it.

export const SHOP_ENTRY = 'commera'
const BASE = '/commera'
const PLACES = ['top', 'menu', 'both', 'auto']
const OFF_THE_PAGE = 'neo-shop-tabs-in-menu'

/**
 * The rows of the menu: the head's tabs, the pages without one, and Settings last, as on the head. An account that is not
 * the shop's `admin` opens the plugins' pages alone: the router sends it back from every tab, so none is listed.
 */
export function menuItems(tabs, more, { admin = true } = {}) {
  const row = (item) => ({ key: item.id ?? item.to, label: item.label, to: item.to })
  const own = admin ? tabs : []
  const settings = own.filter((tab) => tab.id === 'settings')
  return [...own.filter((tab) => tab.id !== 'settings'), ...more, ...settings].map(row)
}

/**
 * The key of the row of the page in front: its tab's (`tab`, shopTabs.js), or, for a page that lights none on the head - one
 * listed under « More », the site editor's, which draws no head -, that of the row whose address it is (`target`, nav.js).
 */
export function keyInFront(rows, tab, target) {
  if (tab && tab !== 'more') return tab
  return rows.find((row) => row.to === target)?.key ?? null
}

/**
 * Installs the object the chrome reads. `items` returns the rows (menuItems), `activeKey` the key of the page in front,
 * `go(to)` opens a page of the shop, `save(place)` keeps the reader's choice on their account. The rows are known from the
 * boot on: an account that has none installs nothing, and the entry is a plain link, with no caret over an empty list.
 */
export function installShopTabs(win, { items, activeKey, go, save }) {
  if (!items().length) return { publish: () => {} }
  const say = (type) => win.dispatchEvent(new win.CustomEvent(type))
  const boot = () => win.frappe?.boot || {}
  const autoOn = () => Boolean(boot().neo_tabs_auto)
  const fallback = () => (autoOn() ? 'auto' : 'top')

  function now() {
    const kept = boot().user?.defaults?.neo_tabs
    if (!PLACES.includes(kept)) return fallback()
    if (kept === 'auto' && !autoOn()) return 'top'
    return kept === 'both' && autoOn() ? 'auto' : kept
  }

  const list = () => {
    const front = activeKey()
    return {
      entry: SHOP_ENTRY,
      space: SHOP_ENTRY,
      items: items().map((item) => ({
        key: item.key,
        label: item.label,
        href: `${BASE}${item.to}`,
        active: item.key === front,
      })),
    }
  }

  let drawn = new Set()
  const applyPlace = () => {
    win.document.documentElement.classList.toggle(OFF_THE_PAGE, now() === 'menu' && drawn.has(SHOP_ENTRY))
  }

  win.neoffice_tabs = {
    now,
    set(place) {
      const chosen = PLACES.includes(place) && !(place === 'auto' && !autoOn()) ? place : fallback()
      if (chosen === now()) return
      const user = (win.frappe.boot.user ||= {})
      user.defaults = { ...(user.defaults || {}), neo_tabs: chosen }
      save(chosen)
      applyPlace()
      say('neo-tabs-change')
    },
    of: (entry) => Promise.resolve(entry === SHOP_ENTRY ? list() : null),
    go(space, key) {
      const item = space === SHOP_ENTRY && items().find((row) => row.key === key)
      if (!item) return false
      go(item.to)
      return true
    },
    here: () => list(),
    drawn(entries) {
      drawn = new Set(entries)
      applyPlace()
    },
  }

  return {
    /** The page changed: the chrome reads the list again. */
    publish: () => say('neo-tabs-here'),
  }
}
