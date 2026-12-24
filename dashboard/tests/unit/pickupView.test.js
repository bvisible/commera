//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  firstSession,
  keepSession,
  methodOptions,
  pickupTheme,
  planPayment,
  stockText,
  tillParams,
  waitingText,
} from '../../src/components/order/pickupView.js'
import { narrowOrders } from '../../src/components/order/orderExport.js'
import { deriveOrderFulfilmentStatus, deriveOrderPaymentBadge } from '../../src/components/order/fulfilmentView.js'

const till = (name, extra = {}) => ({
  name,
  till: `Till ${name}`,
  is_mine: false,
  modes: { cash: ['Cash'], card: ['Card'], twint: [] },
  ...extra,
})
const tills = (sessions, extra = {}) => ({ sessions, others: 0, modes: { cash: ['Cash'], card: ['Card', 'Debit'], twint: ['Twint'] }, ...extra })

test('a pickup waits for the shop in amber, for its buyer in green, for nobody in gray', () => {
  assert.equal(pickupTheme('to_fulfil'), 'amber')
  assert.equal(pickupTheme('delivery_note_drafted'), 'green')
  assert.equal(pickupTheme('delivered'), 'gray')
})

test('how long an order has been ready counts days, not hours', () => {
  const now = new Date(2026, 11, 24, 8, 0)
  assert.equal(waitingText('2026-12-24 07:10:00', now), '')
  assert.equal(waitingText('2026-12-23 23:50:00', now), 'yesterday')
  assert.equal(waitingText('2026-12-20 23:50:00', now), '4 days')
  assert.equal(waitingText(null, now), '')
})

test('a line to prepare says what is at the place, and where the rest is', () => {
  assert.equal(stockText({ place: 'Shop', here: 6, elsewhere: [] }), 'Shop · 6 in stock')
  assert.equal(stockText({ place: 'Shop', here: 0, elsewhere: [{ label: 'Store room', qty: 3 }] }), 'Shop · 0 in stock · Store room: 3')
  assert.equal(stockText(undefined), '')
})

test('the only open till is taken; of several, only the merchant’s own is chosen for them', () => {
  assert.equal(firstSession([till('A')]), 'A')
  assert.equal(firstSession([till('A'), till('B', { is_mine: true })]), 'B')
  assert.equal(firstSession([till('A'), till('B')]), '')
  assert.equal(firstSession([]), '')
})

test('a till closed since is never replaced by another one the merchant did not choose', () => {
  assert.equal(keepSession([till('A'), till('B')], 'B'), 'B')
  assert.equal(keepSession([till('A')], 'B'), '')
  assert.equal(keepSession([till('A')], ''), 'A')
  assert.equal(keepSession([till('A')], '', true), '')
  assert.equal(planPayment(tills([till('A')]), { method: 'cash', session: keepSession([till('A')], 'B') }).gap, 'choose')
})

test('money goes in the chosen till, by the mode that till takes', () => {
  const plan = planPayment(tills([till('A')]), { method: 'card', session: 'A' })
  assert.deepEqual(plan, { session: 'A', modes: ['Card'], gap: '' })
  assert.deepEqual(tillParams(tills([till('A')]), plan, ''), {
    mode_of_payment: 'Card',
    till_session: 'A',
    tills_shown: '["A"]',
  })
})

test('a till that lacks the method never holds the payment back: the window says so', () => {
  const plan = planPayment(tills([till('A')]), { method: 'twint', session: 'A' })
  assert.deepEqual(plan, { session: '', modes: ['Twint'], gap: 'lacks' })
  assert.equal(tillParams(tills([till('A')]), plan, 'Cash').till_session, undefined)
  assert.equal(tillParams(tills([till('A')]), plan, 'Cash').mode_of_payment, 'Twint')
})

test('without an open till the money is on the order alone, and several tills wait for a choice', () => {
  assert.equal(planPayment(tills([]), { method: 'cash', session: '' }).gap, 'none')
  assert.equal(planPayment(tills([], { others: 2 }), { method: 'cash', session: '' }).gap, 'others')
  assert.equal(planPayment(tills([till('A'), till('B')]), { method: 'cash', session: '' }).gap, 'choose')
  assert.deepEqual(planPayment(tills([till('A')]), { method: 'later', session: 'A' }), { session: '', modes: [], gap: '' })
  assert.deepEqual(planPayment(tills([till('A')]), { method: 'Bank transfer', session: 'A' }), { session: '', modes: [], gap: '' })
})

test('the counter takes cash, a card or TWINT', () => {
  assert.deepEqual(methodOptions([{ value: 'later', label: 'Not yet' }]).map(({ value }) => value), ['cash', 'card', 'twint', 'later'])
})

test('the list and the export narrow the pickups to a stage as they do the parcels', () => {
  const list = { search: '', sort: { key: 'date', direction: 'desc' }, filters: [], stage: 'ready' }
  assert.equal(narrowOrders({ ...list, tab: 'to_collect' }).stage, 'ready')
  assert.equal(narrowOrders({ ...list, tab: 'unpaid' }).stage, undefined)
})

test('the badges of a pickup keep the words of the server', () => {
  const order = { pickup: {}, state: { key: 'delivery_note_drafted', label: 'Ready for pickup' }, packages: [] }
  const status = deriveOrderFulfilmentStatus(order)
  assert.equal(status.label(), 'Ready for pickup')
  assert.equal(status.theme, 'green')
  assert.deepEqual(deriveOrderPaymentBadge({ ...order, payment_state: { key: 'at_pickup', label: 'To collect at pickup' } }), {
    label: 'To collect at pickup',
    theme: 'amber',
  })
})
