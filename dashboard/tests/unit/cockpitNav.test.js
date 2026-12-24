// //// Neoffice — added file (no upstream equivalent): the dashboard's menu in the shared Neoffice chrome (NeoCockpit).
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { test } from 'node:test'
import { cockpitIcon, cockpitSections } from '../../src/ia/cockpitNav.js'
import { CORE_SECTIONS, NAV_ITEMS, REPORTS } from '../../src/ia/navItems.js'

const go = () => {}
const search = { label: 'Search', icon: 'lucide-search', shortcut: 'Mod+K', onClick: () => {} }

test('every destination of the dashboard has a drawing the chrome knows, so a page added upstream is mapped on purpose', () => {
  // Those of NAV_ITEMS too: a page the boot leaves out here (the automations, the questions) is a row at a merchant's.
  const destinations = [...CORE_SECTIONS.flatMap((section) => section.items), ...Object.values(NAV_ITEMS)].flatMap((item) => item.children ?? [item])
  assert.ok(destinations.length >= 12)
  for (const item of destinations) {
    assert.notEqual(cockpitIcon(item), 'lucide-circle', `${item.label} (${item.to}) has no icon of its own in cockpitNav.js`)
  }
})

test('a plugin that names a lucide icon keeps it, and a component or a missing icon falls back to the circle', () => {
  assert.equal(cockpitIcon({ label: 'Loyalty', icon: 'lucide-heart-pulse' }), 'lucide-heart-pulse')
  assert.equal(cockpitIcon({ label: 'Flow', icon: () => null }), 'lucide-circle')
  assert.equal(cockpitIcon({ label: 'Nothing' }), 'lucide-circle')
})

test('an application whose logo the chrome cannot draw has an icon of its own, never the circle', () => {
  const logo = () => null
  const shipped = readdirSync(new URL('../../../core_plugins', import.meta.url), { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && readdirSync(new URL(`../../../core_plugins/${entry.name}`, import.meta.url)).some((file) => file.startsWith('plugin.config')))
    .map((entry) => entry.name)
  assert.ok(shipped.includes('crm') && shipped.includes('helpdesk'))
  const icons = shipped.map((app) => cockpitIcon({ app, label: app, icon: logo }))
  assert.ok(!icons.includes('lucide-circle'), `${shipped} are drawn ${icons}`)
  assert.equal(new Set(icons).size, icons.length, 'two applications wear the same icon')
  // One nobody mapped, with a logo or with upstream's own default that the chrome does not know.
  assert.equal(cockpitIcon({ app: 'loyalty', label: 'Loyalty', icon: logo }), 'lucide-package-plus')
  assert.equal(cockpitIcon({ app: 'loyalty', label: 'Loyalty', icon: 'lucide-blocks' }), 'lucide-package-plus')
  assert.equal(cockpitIcon({ app: 'loyalty', label: 'Loyalty', icon: 'lucide-heart-pulse' }), 'lucide-heart-pulse')
})

test('the sections keep their order and labels, the search row goes to the chrome, and the reports become a section of their own', () => {
  const primary = CORE_SECTIONS[0]
  const sections = [{ ...primary, items: [primary.items[0], search, ...primary.items.slice(1)] }, ...CORE_SECTIONS.slice(1)]
  const menu = cockpitSections(sections, { activeTarget: '/orders', go })

  assert.deepEqual(
    menu.map((section) => section.label),
    [undefined, 'Analytics', 'Catalog', 'Storefront'],
  )
  const labels = menu.flatMap((section) => section.items.map((item) => item.label))
  assert.ok(!labels.includes('Search'), 'the chrome has its own search bar')
  assert.deepEqual(
    menu[1].items.map((item) => item.label),
    REPORTS.map((report) => report.label),
  )
  assert.ok(!menu[0].items.some((item) => item.label === 'Analytics'), 'a parent row is not a destination of the chrome')
})

test('only the row of the page in front is lit, and a row with a destination routes there', () => {
  const visited = []
  const menu = cockpitSections(CORE_SECTIONS, { activeTarget: '/analytics/inventory', go: (path) => visited.push(path) })
  const rows = menu.flatMap((section) => section.items)
  assert.deepEqual(
    rows.filter((item) => item.active).map((item) => item.label),
    ['Inventory report'],
  )
  rows.find((item) => item.label === 'Orders').onClick()
  assert.deepEqual(visited, ['/orders'])
})

test('an action row without a destination runs its own action and is never lit', () => {
  let ran = 0
  const menu = cockpitSections(
    [{ id: 'plugins', label: 'Plugins', items: [{ label: 'Flow', icon: () => null, onClick: () => ran++ }] }],
    { activeTarget: undefined, go },
  )
  const [flow] = menu[0].items
  assert.equal(flow.active, false)
  flow.onClick()
  assert.equal(ran, 1)
})

test('a section left with no row is dropped', () => {
  assert.deepEqual(cockpitSections([{ id: 'empty', label: 'Nothing', items: [search] }], { go }), [])
})

//// Neoffice — Nora's row is not drawn: the chrome's own orb button opens her, and a row cannot draw the orb.
test('Nora is the chrome orb button, so her row is not drawn a second time', () => {
  const nora = { label: 'Nora', icon: () => null, shortcut: 'Mod+I', nora: true, onClick: () => {} }
  const home = CORE_SECTIONS[0].items[0]
  const menu = cockpitSections([{ id: 'primary', items: [home, nora] }], { activeTarget: undefined, go })
  assert.deepEqual(
    menu[0].items.map((item) => item.label),
    [home.label],
  )
})

test('in French no two rows or sections of the menu say « Boutique »: the report and the section have their own words', () => {
  const catalogue = readFileSync(new URL('../../../commera/locale/fr.po', import.meta.url), 'utf8')
  const french = (label) => catalogue.match(new RegExp(`\\nmsgid "${label}"\\nmsgstr "(.+)"`))?.[1] ?? label
  const rows = [...Object.values(NAV_ITEMS), ...REPORTS].map((item) => french(item.label))
  assert.ok(rows.includes('Rapport de la vitrine'))
  assert.deepEqual(rows.filter((label) => label === 'Boutique'), [])
  assert.match(catalogue, /msgctxt "Menu section"\nmsgid "Storefront"\nmsgstr "Boutique en ligne"/)
})
