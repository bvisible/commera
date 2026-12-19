// //// Neoffice — added file (no upstream equivalent): the shop's group of the shell's search bar and how Nora is asked in it.
import assert from 'node:assert/strict'
import { test } from 'node:test'

// The boot payload of a Swiss shop: the symbol first and no space, apostrophes between the thousands.
Object.assign(globalThis, {
  lang: 'fr',
  currency: 'CHF',
  number_format: "#'###.##",
  currency_symbols: { CHF: 'CHF' },
  money_formats: { CHF: { precision: 2, fraction_precision: 2 } },
  date_formats: {},
})
const { commeraProvider, orderRow, productRow, customerRow, collectionRow, toneOf, REST_PLACES } = await import('../../src/data/shellProvider.js')

const nothing = async () => null
const places = REST_PLACES.concat('/inventory').map((to) => ({ to, label: to.slice(1), run: () => {} }))

const build = (overrides = {}) =>
  commeraProvider({
    push: () => {},
    reads: { products: nothing, orders: nothing, customers: nothing, collections: nothing },
    commands: () => [],
    places: () => places,
    starters: [],
    where: () => 'Commera · Orders',
    ...overrides,
  })

test('the group is the shop, here, and says where the person is in the conversation head', () => {
  const provider = build()
  assert.equal(provider.id, 'commera')
  assert.equal(provider.here(), true)
  assert.equal(provider.context(), 'Commera · Orders')
})

test('at rest it offers the four places of the shop and Nora\'s starters, never a place it has not got', () => {
  const starters = [{ id: 'parcels', label: 'Orders to ship', prompt: 'Where are my parcels at?' }]
  const rest = build({ starters }).rest()
  assert.deepEqual(rest.goTo.map((place) => place.id), ['/orders', '/products', '/customers', '/discounts'])
  assert.deepEqual(rest.starters, starters)
  const fewer = build({ places: () => places.filter((place) => place.to !== '/discounts') }).rest()
  assert.deepEqual(fewer.goTo.map((place) => place.id), ['/orders', '/products', '/customers'])
  assert.deepEqual(build().rest().starters, [])
})

test('a name finds the products, orders, customers and collections, then the commands that match', async () => {
  const moved = []
  const provider = build({
    push: (target) => moved.push(target),
    reads: {
      products: async () => ({ products: [{ name: 'chair-1', title: 'Oak chair', price_from: 19.9, price_to: 24.5 }] }),
      orders: async () => ({ orders: [{ name: 'SO-1', customer: 'Anna', total: 26.9, state: { key: 'unfulfilled', label: 'To ship' } }] }),
      customers: async () => ({ customers: [{ id: 'CUST-1', name: 'Anna Keller', city: 'Bern' }] }),
      collections: async () => ({ collections: [{ name: 'chairs', title: 'Chairs', count: 3 }] }),
    },
    commands: () => [{ id: 'new-product', label: 'Add new product', run: () => {} }],
  })
  const rows = await provider.search(' chair ')
  assert.deepEqual(rows.map((row) => row.id), ['product:chair-1', 'order:SO-1', 'customer:CUST-1', 'collection:chairs', 'command:new-product'])
  assert.deepEqual(rows.map((row) => row.kind), ['record', 'record', 'record', 'record', 'command'])
  rows[0].run()
  rows[1].run()
  rows[2].run()
  rows[3].run()
  assert.deepEqual(moved, ['/products/chair-1', '/orders/SO-1', '/customers/CUST-1', { name: 'CollectionDetail', params: { id: 'chairs' } }])
})

test('an amount and a price keep their centimes in the rows, and an order carries its state as a pill', () => {
  assert.equal(productRow({ name: 'a', title: 'A', price_from: 19.9, price_to: 19.9 }, () => {}).sub, 'CHF19.90')
  assert.equal(productRow({ name: 'a', title: 'A', price_from: 19.9, price_to: 24.5 }, () => {}).sub, 'CHF19.90 – CHF24.50')
  const order = orderRow({ name: 'SO-1', customer: 'Anna', total: 26.9, state: { key: 'unfulfilled', label: 'To ship' } }, () => {})
  assert.equal(order.sub, 'Anna · CHF26.90')
  assert.deepEqual(order.pill, { text: 'To ship', tone: 'danger' })
  assert.equal(orderRow({ name: 'SO-2', customer: 'Bo', total: 5 }, () => {}).pill, undefined)
  assert.equal(customerRow({ id: 'C', name: 'Anna', city: undefined }, () => {}).sub, '')
  assert.equal(collectionRow({ name: 'c', title: 'C', count: 3 }, () => {}).sub, '3 products')
})

test('a read that was refused leaves the others: a person who cannot read orders still finds the products', async () => {
  const provider = build({
    reads: { products: async () => ({ products: [{ name: 'p', title: 'P', price_from: 1, price_to: 1 }] }), orders: nothing, customers: nothing, collections: nothing },
  })
  assert.deepEqual((await provider.search('p')).map((row) => row.id), ['product:p'])
})

test('nothing typed finds nothing, and the state of an order says its tone in the bar\'s four words', async () => {
  assert.deepEqual(await build().search('   '), [])
  assert.equal(toneOf('delivered'), 'ok')
  assert.equal(toneOf('no-such-state'), 'plain')
})
