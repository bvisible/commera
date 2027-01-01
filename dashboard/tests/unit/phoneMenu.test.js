import assert from 'node:assert/strict'
import { test } from 'node:test'
import { CORE_SECTIONS, NAV_ITEMS } from '../../src/ia/navItems.js'
import { getPhoneMenuSections } from '../../src/ia/phoneMenu.js'

const tabs = [NAV_ITEMS.home, NAV_ITEMS.orders, NAV_ITEMS.products]
const labels = (sections) => sections.map((section) => section.label)

//// Neoffice — our order: the pages of every day first, then the catalogue, then the online store (upstream: Selling and Marketing groups)
test('the sidebar opens with Home and the pages of every day, then the catalog, then the storefront', () => {
  assert.equal(CORE_SECTIONS[0].items[0], NAV_ITEMS.home)
  assert.deepEqual(CORE_SECTIONS.map((section) => section.id), ['primary', 'catalog', 'storefront'])
  const { home, orders, quotes, customers, discounts, analytics } = NAV_ITEMS
  assert.deepEqual(CORE_SECTIONS[0].items, [home, orders, quotes, customers, discounts, analytics])
  assert.equal(CORE_SECTIONS[1].items.at(-1), NAV_ITEMS.giftCards)
  assert.equal(CORE_SECTIONS[2].items.at(-1), NAV_ITEMS.reviews)
})

test('every core page is in the sidebar once', () => {
  const items = CORE_SECTIONS.flatMap((section) => section.items)
  assert.equal(new Set(items).size, items.length)
  //// Neoffice — categories and questions need the theme, automations an engine: this bare site has neither
  const notOffered = [NAV_ITEMS.categories, NAV_ITEMS.questions, NAV_ITEMS.automations]
  assert.deepEqual(new Set(items), new Set(Object.values(NAV_ITEMS).filter((item) => !notOffered.includes(item))))
})

test('the phone menu holds every page without a tab, reports last', () => {
  const menu = getPhoneMenuSections(CORE_SECTIONS, tabs)
  assert.deepEqual(labels(menu), [undefined, 'Catalog', 'Storefront', 'Analytics']) //// Neoffice — our sections
  const items = menu.flatMap((section) => section.items)
  for (const tab of tabs) assert.ok(!items.includes(tab))
  assert.ok(items.includes(NAV_ITEMS.customers))
})

test('a plugin with several pages gets its own heading, and empty sections are dropped', () => {
  const page = { label: 'Jobs', to: '/plugins/jobs/list' }
  const plugin = { label: 'Jobs app', to: '/plugins/jobs', children: [page] }
  const menu = getPhoneMenuSections([{ id: 'plugins', label: 'Plugins', items: [plugin] }], [])
  assert.deepEqual(menu, [{ id: '/plugins/jobs', label: 'Jobs app', items: [page] }])
})
