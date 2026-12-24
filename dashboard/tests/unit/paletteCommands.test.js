import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readFileSync } from 'node:fs'
//// Neoffice — the Nora rows left the palette with it: the shell's bar carries her
import { CREATE_COMMANDS, EXTRA_DESTINATIONS, navigationCommands } from '../../src/ia/commands.js'
import { CORE_SECTIONS } from '../../src/ia/navItems.js'

const commands = navigationCommands(CORE_SECTIONS)
const commandTargets = commands.map((command) => command.to)

function sidebarTargets(sections) {
  return sections.flatMap((section) =>
    section.items.flatMap((item) => (item.children ? item.children.map((child) => child.to) : [item.to])),
  )
}

test('every sidebar destination has a palette command', () => {
  const targets = sidebarTargets(CORE_SECTIONS)
  assert.ok(targets.includes('/storefront/site/menus')) // //// Neoffice — the site editor
  for (const to of targets) assert.ok(commandTargets.includes(to), `no command for ${to}`)
})

test('a disclosure parent is not a command, its reports are, under its name', () => {
  assert.ok(!commandTargets.includes('/analytics'))
  //// Neoffice — upstream's address is /analytics/sales, which leads to this one
  const revenue = commands.find((command) => command.to === '/analytics/revenue')
  assert.equal(revenue.suffix, 'Analytics')
})

test('tools reached from a section are commands too, filed under that section', () => {
  for (const { to } of EXTRA_DESTINATIONS) {
    assert.equal(commands.find((command) => command.to === to)?.suffix, 'Catalog')
  }
})

test('a store without core sections gets no core destinations', () => {
  assert.deepEqual(navigationCommands([{ id: 'plugins', label: 'Plugins', items: [{ label: 'Jobs', to: '/plugins/jobs' }] }]), [])
})

test('command ids are unique', () => {
  const ids = [...commands, ...CREATE_COMMANDS].map((command) => command.id)
  assert.equal(new Set(ids).size, ids.length)
})

test('Navigation is found by the words merchants type', () => {
  const navigation = commands.find((command) => command.to === '/storefront/site/menus') // //// Neoffice
  for (const word of ['menu', 'header', 'footer']) assert.ok(navigation.keywords.includes(word))
})

test('every record a merchant creates from the dashboard has an "add new" command', () => {
  const ids = CREATE_COMMANDS.map((command) => command.id)
  for (const id of ['new-product', 'new-collection', 'new-discount', 'new-attribute', 'new-menu', 'new-page', 'new-theme']) {
    assert.ok(ids.includes(id), `missing ${id}`)
  }
  for (const command of CREATE_COMMANDS) {
    assert.ok(typeof command.run === 'function' || command.to, `${command.id} does nothing`)
    assert.ok(command.keywords.includes('add') && command.keywords.includes('new'))
  }
})

test('every ?new=1 target page opens its dialog from the query', () => {
  const pages = {
    '/collections': 'pages/Collections.vue',
    '/discounts': 'pages/Discounts.vue',
    '/automations': 'pages/Automations.vue',
    '/attributes': 'pages/Attributes.vue',
    // //// Neoffice — its screen is left for the site editor
    '/storefront/theme': 'pages/storefront/Themes.vue',
  }
  for (const command of CREATE_COMMANDS.filter((each) => each.to?.query?.new)) {
    const file = pages[command.to.path]
    assert.ok(file, `no page mapped for ${command.to.path}`)
    const source = readFileSync(new URL(`../../src/${file}`, import.meta.url), 'utf8')
    assert.match(source, /useCreateQuery\(/, `${file} ignores ?new=1`)
  }
})

// //// Neoffice — the shop's menus are the site's: its own menu screen is left for the site editor.
test('the old menu addresses and "add new menu" lead to the site editor, and its screens are no longer routed', () => {
  const router = readFileSync(new URL('../../src/router.js', import.meta.url), 'utf8')
  for (const screen of ['storefront/Navigation.vue', 'storefront/NavigationMenu.vue']) {
    assert.ok(!router.includes(screen), `${screen} is still routed`)
  }
  for (const path of ['/storefront/menus', '/storefront/menus/:menu', '/storefront/navigation', '/storefront/navigation/:menu']) {
    assert.ok(router.includes(`{ path: '${path}', redirect: '/storefront/site/menus' }`), `${path} leads nowhere`)
  }
  assert.equal(CREATE_COMMANDS.find((command) => command.id === 'new-menu').to, '/storefront/site/menus')
})

// //// Neoffice — the shop's information pages are the site's own pages: their screens are left for the site editor.
test('the old page addresses, the sidebar and "add new info page" lead to the site editor', () => {
  const router = readFileSync(new URL('../../src/router.js', import.meta.url), 'utf8')
  for (const screen of ['storefront/Pages.vue', 'storefront/PageDetail.vue']) {
    assert.ok(!router.includes(screen), `${screen} is still routed`)
  }
  for (const path of ['/storefront/pages', '/storefront/pages/new', '/storefront/pages/:name']) {
    assert.ok(router.includes(`{ path: '${path}', redirect: '/storefront/site/pages' }`), `${path} leads nowhere`)
  }
  assert.equal(CREATE_COMMANDS.find((command) => command.id === 'new-page').to, '/storefront/site/pages')
  assert.ok(commandTargets.includes('/storefront/site/pages'))
  assert.ok(!commandTargets.includes('/storefront/pages'))
})
//// Neoffice — the test of the Nora rows went with NORA_COMMANDS
