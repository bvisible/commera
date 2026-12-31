// //// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { getBuyerName, hasKeys, isOffered, lacksPickupPlace, listOwnFields, putInOrder, sharesName } from '../../src/utils/neoPaymentState.js'

test('a method left on without its account is not offered', () => {
  assert.equal(isOffered({ enabled: true, missing: ['provider_account'] }), false)
})

test('a method is offered when it is on and lacks nothing', () => {
  assert.equal(isOffered({ enabled: true, missing: [] }), true)
  assert.equal(isOffered({ enabled: true }), true)
  assert.equal(isOffered({ enabled: false, missing: [] }), false)
})

const card = (...fields) => ({ read_only: false, groups: [{ label: 'One', fields }] })
const secret = { fieldname: 'private_key', is_secret: true }
const plain = (fieldname) => ({ fieldname, is_secret: false })

test('a gateway asks each of its keys in one place', () => {
  const stripe = card(plain('public_key'), secret, plain('mode'))
  assert.equal(hasKeys(stripe), true)
  assert.deepEqual(listOwnFields(stripe), [])
})

test('a method without a secret keeps its fields in its window, its customer group apart', () => {
  const transfer = card(plain('instructions'), plain('only_customer_group'))
  assert.equal(hasKeys(transfer), false)
  assert.deepEqual(listOwnFields(transfer).map((field) => field.fieldname), ['instructions'])
  assert.deepEqual(listOwnFields({ ...transfer, read_only: true }), [])
})

test('an account connected in Neoffice leaves nothing to fill in here', () => {
  const connected = { read_only: false, groups: [], connection: { is_connected: true } }
  assert.equal(hasKeys(connected), false)
  assert.deepEqual(listOwnFields(connected), [])
})

test('the buyer reads the name of the merchant, else ours, never the brand of a gateway', () => {
  const stripe = { slug: 'stripe', label: 'Stripe' }
  assert.equal(getBuyerName(stripe, { name: 'Carte', first_name: 'Credit Card' }), 'Carte')
  assert.equal(getBuyerName(stripe, { name: '', first_name: 'Credit Card' }), 'Credit Card')
  assert.equal(getBuyerName(stripe, undefined), 'Stripe')
})

test('two methods under one name are told to the merchant, when one buyer can be offered both', () => {
  const [stripe, payrexx, transfer] = ['stripe', 'payrexx', 'transfer'].map((slug) => ({ slug, label: slug, enabled: true, missing: [] }))
  const everywhere = { shops: [], customer_groups: [] }
  const rules = {
    stripe: { ...everywhere, first_name: 'Credit Card' },
    payrexx: { ...everywhere, first_name: 'Credit Card' },
    transfer: { ...everywhere, first_name: 'Bank Transfer' },
  }
  const cards = [stripe, payrexx, transfer]
  assert.deepEqual(cards.map((one) => sharesName(one, cards, rules)), [true, true, false])
  const renamed = { ...rules, transfer: { ...rules.transfer, name: ' credit card' } }
  assert.equal(sharesName(transfer, cards, renamed), true)

  const off = [stripe, { ...payrexx, enabled: false }]
  assert.deepEqual(off.map((one) => sharesName(one, off, rules)), [false, false], 'nobody reads one that is off')
  const apart = { ...rules, stripe: { ...rules.stripe, shops: ['Sion'] }, payrexx: { ...rules.payrexx, shops: ['Paris'] } }
  assert.equal(sharesName(stripe, cards, apart), false, 'no shop offers both')
  assert.equal(sharesName(stripe, cards, {}), false, 'the names are not read yet')
})

test('the list shows the order just chosen, a method it does not name last', () => {
  const cards = ['stripe', 'paypal', 'on_account'].map((slug) => ({ slug }))
  const slugs = (list) => list.map((one) => one.slug)
  assert.deepEqual(slugs(putInOrder(cards, [])), ['stripe', 'paypal', 'on_account'])
  assert.deepEqual(slugs(putInOrder(cards, ['on_account', 'stripe'])), ['on_account', 'stripe', 'paypal'])
  assert.deepEqual(slugs(cards), ['stripe', 'paypal', 'on_account'])
})

test('paying in store waits for a place to collect from', () => {
  const card = { slug: 'pay_at_pickup', enabled: 1, missing: [] }

  assert.equal(lacksPickupPlace(card, 0), true)
  assert.equal(lacksPickupPlace(card, 1), false)
  assert.equal(lacksPickupPlace(card, null), false, 'the places are not read yet: nothing is claimed')
  assert.equal(lacksPickupPlace({ ...card, enabled: 0 }, 0), false)
  assert.equal(lacksPickupPlace({ ...card, slug: 'stripe' }, 0), false)
})

test('a link of the window opens a tab that exists: an unknown one falls back to the first', () => {
  const read = (path) => readFileSync(new URL(`../../src/${path}`, import.meta.url), 'utf8')
  const tabs = [...read('ia/settings.js').matchAll(/^ +value: '([\w-]+)'/gm)].map(([, tab]) => tab)
  const asked = [...read('components/neo/NeoPaymentDrawer.vue').matchAll(/openTab\('([\w-]+)'\)/g)].map(([, tab]) => tab)

  assert.equal(asked.length, 2)
  for (const tab of asked) assert.ok(tabs.includes(tab), tab)
})
