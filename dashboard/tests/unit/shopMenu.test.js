// //// Neoffice — added file (no upstream equivalent): the shop's tabs under its entry of Neoffice's menu (ia/menuTabs.js).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

import { installShopTabs, keyInFront, menuItems, SHOP_ENTRY } from '../../src/ia/menuTabs.js'

const TABS = [
  { id: 'home', to: '/', label: 'Home' },
  { id: 'orders', to: '/orders', label: 'Orders' },
  { id: 'settings', to: '/settings', label: 'Settings' },
]
const MORE = [{ to: '/storefront/theme', label: 'Themes' }]

function page(boot) {
  const events = []
  const classes = new Set()
  const win = {
    frappe: { boot },
    CustomEvent: class {
      constructor(type) {
        this.type = type
      }
    },
    dispatchEvent: (event) => events.push(event.type),
    document: {
      documentElement: {
        classList: {
          toggle: (name, on) => (on ? classes.add(name) : classes.delete(name)),
        },
      },
    },
  }
  return { win, events, classes }
}

function install(boot = { neo_tabs_auto: 1, user: { defaults: {} } }) {
  const host = page(boot)
  const gone = []
  const saved = []
  const api = installShopTabs(host.win, {
    items: () => menuItems(TABS, MORE),
    activeKey: () => 'orders',
    go: (to) => gone.push(to),
    save: (place) => saved.push(place),
  })
  return { ...host, api, gone, saved, tabs: host.win.neoffice_tabs }
}

test('the menu lists the tabs of the head, then the pages without one, settings last', () => {
  assert.deepEqual(
    menuItems(TABS, MORE).map((item) => [item.key, item.to]),
    [
      ['home', '/'],
      ['orders', '/orders'],
      ['/storefront/theme', '/storefront/theme'],
      ['settings', '/settings'],
    ],
  )
})

test('the page in front is marked by its tab, or by its address when it draws no head of its own', () => {
  const rows = menuItems([...TABS, { id: 'menus', to: '/storefront/site/menus', label: 'Menus' }], MORE)
  assert.equal(keyInFront(rows, 'orders', '/orders'), 'orders', 'a detail page keeps its tab')
  assert.equal(keyInFront(rows, 'more', '/storefront/theme'), '/storefront/theme')
  // The menus are the site editor's: no tab is lit there (shopTabs.js `routes: []`), its row is.
  assert.equal(keyInFront(rows, null, '/storefront/site/menus'), 'menus')
  assert.equal(keyInFront(rows, null, '/nowhere'), null)
  assert.equal(keyInFront(rows, null, null), null)
})

test("an account of the plugins alone gets its pages and none of the shop's tabs, which send it back", () => {
  const plugin = [{ to: '/plugins/a/page', label: 'A page' }]
  assert.deepEqual(
    menuItems(TABS, plugin, { admin: false }).map((item) => item.to),
    ['/plugins/a/page'],
  )
  assert.deepEqual(menuItems(TABS, [], { admin: false }), [])
})

test('an account with no page to list gets no caret: the menu finds no tabs to unfold', () => {
  const { win, events } = page({ neo_tabs_auto: 1 })
  const api = installShopTabs(win, { items: () => [], activeKey: () => null, go: () => {}, save: () => {} })
  assert.equal(win.neoffice_tabs, undefined)
  api.publish()
  assert.deepEqual(events, [])
})

test('the entry of the shop has its tabs, lit on the page in front, and the other entries have none', async () => {
  const { tabs } = install()
  const list = await tabs.of(SHOP_ENTRY)
  assert.equal(list.entry, SHOP_ENTRY)
  assert.deepEqual(
    list.items.map((item) => [item.label, item.href, item.active]),
    [
      ['Home', '/commera/', false],
      ['Orders', '/commera/orders', true],
      ['Themes', '/commera/storefront/theme', false],
      ['Settings', '/commera/settings', false],
    ],
  )
  assert.equal(await tabs.of('Website'), null)
  assert.equal(tabs.here().entry, SHOP_ENTRY)
})

test('a tab is opened in the shop, and only one of its own', () => {
  const { tabs, gone } = install()
  assert.equal(tabs.go(SHOP_ENTRY, 'orders'), true)
  assert.equal(tabs.go(SHOP_ENTRY, 'nothing'), false)
  assert.equal(tabs.go('Website', 'orders'), false)
  assert.deepEqual(gone, ['/orders'])
})

test('the choice is the one the reader keeps in the desk', () => {
  assert.equal(install({ neo_tabs_auto: 1 }).tabs.now(), 'auto')
  assert.equal(install({}).tabs.now(), 'top')
  assert.equal(install({ neo_tabs_auto: 1, user: { defaults: { neo_tabs: 'menu' } } }).tabs.now(), 'menu')
  assert.equal(install({ neo_tabs_auto: 1, user: { defaults: { neo_tabs: 'both' } } }).tabs.now(), 'auto')
  assert.equal(install({ user: { defaults: { neo_tabs: 'auto' } } }).tabs.now(), 'top')
})

test('choosing is kept on the account and said to the menu', () => {
  const { tabs, saved, events, win } = install()
  tabs.set('menu')
  assert.equal(tabs.now(), 'menu')
  assert.equal(win.frappe.boot.user.defaults.neo_tabs, 'menu')
  assert.deepEqual(saved, ['menu'])
  assert.deepEqual(events, ['neo-tabs-change'])
  tabs.set('menu')
  assert.deepEqual(saved, ['menu'])
})

test('the head leaves the page only for « menu », and only while the menu draws the list', () => {
  const menu = install({ neo_tabs_auto: 1, user: { defaults: { neo_tabs: 'menu' } } })
  menu.tabs.drawn([SHOP_ENTRY])
  assert.ok(menu.classes.has('neo-shop-tabs-in-menu'))
  menu.tabs.drawn([])
  assert.ok(!menu.classes.has('neo-shop-tabs-in-menu'))
  const auto = install()
  auto.tabs.drawn([SHOP_ENTRY])
  assert.ok(!auto.classes.has('neo-shop-tabs-in-menu'))
})

test('a change of page is said to the menu', () => {
  const { api, events } = install()
  api.publish()
  assert.deepEqual(events, ['neo-tabs-here'])
})

test('in French no page of the menu carries the name of the entry it unfolds under', async () => {
  const { NAV_ITEMS, REPORTS } = await import('../../src/ia/navItems.js')
  const catalogue = readFileSync(new URL('../../../commera/locale/fr.po', import.meta.url), 'utf8')
  const french = (label) => catalogue.match(new RegExp(`\\nmsgid "${label}"\\nmsgstr "(.+)"`))?.[1] ?? label
  const rows = [...Object.values(NAV_ITEMS), ...REPORTS].map((item) => french(item.label))
  assert.ok(rows.includes('Rapport de la vitrine'))
  assert.deepEqual(rows.filter((label) => label === 'Boutique'), [])
})
