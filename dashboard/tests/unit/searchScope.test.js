// //// Neoffice — added file (no upstream equivalent): what the shell's bar offers a person who is not the store admin.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { offeredCommands, shopReads } from '../../src/ia/searchScope.js'

const command = (id) => ({ id })
const lists = {
  goTo: [command('go-orders'), command('go-plugin')],
  create: [command('new-product'), command('import')],
  appearance: [command('appearance')],
  settings: [command('settings'), command('settings-tax')],
  plugins: [command('plugin-run')],
}
const ids = (commands) => commands.map((each) => each.id)

test('the store admin is offered everything, in the order the bar always had', () => {
  assert.deepEqual(ids(offeredCommands({ isAdmin: true, ...lists })), [
    'go-orders', 'go-plugin', 'new-product', 'import', 'appearance', 'settings', 'settings-tax', 'plugin-run',
  ])
})

test('a person who is not the store admin is offered the pages they reach and the appearance, never a create or a settings command', () => {
  assert.deepEqual(ids(offeredCommands({ isAdmin: false, ...lists })), ['go-orders', 'go-plugin', 'appearance', 'plugin-run'])
})

test('the page Quotes is offered while its row is in the menu, and no other time', () => {
  const goTo = [{ id: 'go-orders', to: '/orders' }, { id: 'go-quotes', to: '/quotes' }]
  const pages = (hasQuotes) => ids(offeredCommands({ isAdmin: false, ...lists, goTo, hasQuotes })).slice(0, -2)
  assert.deepEqual(pages(true), ['go-orders', 'go-quotes'])
  assert.deepEqual(pages(false), ['go-orders'])
})

test('the shop\'s reads are the admin\'s own, and a person without them is asked for none', async () => {
  const reads = { products: async () => 'p', orders: async () => 'o', customers: async () => 'c', collections: async () => 'k' }
  assert.equal(shopReads(true, reads), reads)
  const none = shopReads(false, reads)
  assert.deepEqual(Object.keys(none).sort(), ['collections', 'customers', 'orders', 'products'])
  for (const read of Object.values(none)) assert.equal(await read({ text: 'chair' }), null)
})
