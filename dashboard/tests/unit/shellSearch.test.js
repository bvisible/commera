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
const { commeraProvider, orderRow, productRow, customerRow, collectionRow, commandRow, interleave, toneOf } = await import('../../src/data/shellProvider.js')

const nothing = async () => null
const build = (overrides = {}) =>
  commeraProvider({
    push: () => {},
    reads: { products: nothing, orders: nothing, customers: nothing, collections: nothing },
    commands: () => [],
    starters: [],
    ...overrides,
  })

test('the group is the shop, and it is here wherever the person is in the dashboard', () => {
  const provider = build()
  assert.equal(provider.id, 'commera')
  assert.equal(provider.label, 'In Commera')
  assert.equal(provider.here(), true)
})

test('at rest it offers Nora\'s starters as they are, and nothing where Nora is not offered', () => {
  const starters = [{ id: 'parcels', label: 'Orders to ship', prompt: 'Where are my parcels at?' }]
  assert.deepEqual(build({ starters }).rest().starters, starters)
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
  // each row says which kind of document it is, for the icon of the bar's cards
  assert.deepEqual(rows.map((row) => row.doctype), ['Item', 'Sales Order', 'Customer', undefined, 'Page'])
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

test('a return label scanned in the search opens the order on the parcel that bears it', () => {
  const opened = []
  const open = (searched) => orderRow({ name: 'SO 1', customer: 'Anna', total: 5 }, (path) => opened.push(path), searched).run()
  open('99.01.000567.00000199')
  open(' 990100056700000199 ')
  open('9901')
  assert.deepEqual(opened, ['/orders/SO%201?parcel=990100056700000199', '/orders/SO%201?parcel=990100056700000199', '/orders/SO%201'])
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

test('the first rows the bar shows cover every kind the words found, one of each in turn', async () => {
  const many = (kind, count) => Array.from({ length: count }, (_, at) => ({ id: `${kind}${at}`, kind }))
  assert.deepEqual(
    interleave([many('p', 3), many('o', 1), [], many('c', 2)]).map((row) => row.id),
    ['p0', 'o0', 'c0', 'p1', 'c1', 'p2'],
  )
  assert.deepEqual(interleave([[], []]), [])
  // three of each kind at most reach the bar: five products do not push the orders and the gestes away
  const provider = build({
    reads: {
      products: async () => ({ products: Array.from({ length: 5 }, (_, at) => ({ name: `p${at}`, title: `P${at}`, price_from: 1, price_to: 1 })) }),
      orders: async () => ({ orders: [{ name: 'SO-1', customer: 'A', total: 1 }] }),
      customers: nothing,
      collections: nothing,
    },
    commands: () => [{ id: 'go:orders', label: 'Orders', run: () => {} }],
  })
  const ids = (await provider.search('x')).map((row) => row.id)
  assert.deepEqual(ids.slice(0, 3), ['product:p0', 'order:SO-1', 'command:go:orders'])
  assert.equal(commandRow({ id: 'go:orders', label: 'Orders' }).doctype, 'Page')
})

test('a document of a kind the shop shows is opened in the shop, any other is left to the desk', () => {
  const moved = []
  const provider = build({ push: (target) => moved.push(target) })
  assert.equal(provider.open('Sales Order', 'SO-1'), true)
  assert.equal(provider.open('Customer', 'Anna Keller'), true)
  assert.equal(provider.open('Item', 'chair/1'), true)
  assert.deepEqual(moved, ['/orders/SO-1', '/customers/Anna%20Keller', '/products/chair%2F1'])
  assert.equal(provider.open('Task', 'T-1'), false)
  assert.equal(provider.open('Customer', ''), false)
  assert.equal(moved.length, 3)
})
