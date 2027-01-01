//// Neoffice — added file (no upstream equivalent): the cards of an order: nothing to pay, how it was paid, who it is sent to.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { emailBreakParts, orderDueAmount, whenTime } from '../../src/components/order/fulfilmentView.js'
import { loadComponent, mount, shell } from '../helpers/mountVue.js'

const FRENCH = { 'Bank transfer': 'Virement' }
const words = (node) => [node.text, ...node.children.map(words)].filter(Boolean).join(' ')

function readRail(order) {
  const money = (amount) => `CHF ${amount}`
  const rail = loadComponent('components/order/OrderRail', {
    useClipboard: () => ({ copy: () => {} }),
    Avatar: shell,
    Badge: shell,
    Button: shell,
    Tooltip: shell,
    toast: {},
    discountMoney: money,
    initialOf: (name) => String(name ?? '').slice(0, 1),
    moneyIn: money,
    quoteDisplayId: String,
    shortDate: String,
    erpnextLink: String,
    emailCustomer: () => {},
    __: (text) => FRENCH[text] ?? text,
    customerRoute: () => '/',
    quoteRoute: () => '/',
    orderCountLine: () => '',
    emailBreakParts,
    orderDueAmount,
    whenTime,
  })
  const { root } = mount({ render: () => Vue.h(rail, { order: { currency: 'CHF', payments: [], refunds: [], ...order } }) })
  return words(root)
}

test('a free order says the words of the server, never « Paid in full »', () => {
  const text = readRail({ grand_total: 0, paid_amount: 0, payment_state: { key: 'paid', label: 'No payment due' } })
  assert.match(text, /No payment due/)
  assert.doesNotMatch(text, /Paid in full/)
})

test('an order whose goods came back unpaid was charged nothing, never « Paid in full »', () => {
  const text = readRail({ grand_total: 80, paid_amount: 0, amount_due: 0, payment_state: { key: 'not_charged', label: 'Not charged' } })
  assert.match(text, /Not charged/)
  assert.doesNotMatch(text, /Paid in full/)
})

test('an order paid in two times still reads « Paid in full »', () => {
  const text = readRail({
    grand_total: 100,
    paid_amount: 100,
    payments: [{ id: 'a', method: 'Cash', amount: 40 }, { id: 'b', method: 'Cash', amount: 60 }],
    payment_state: { key: 'paid', label: 'Paid' },
  })
  assert.match(text, /Paid in full/)
})

test('an order at 0 that nobody billed yet does not wear the words of its pending payment', () => {
  const text = readRail({ grand_total: 0, paid_amount: 0, payment_state: { key: 'pending', label: 'Payment pending' } })
  assert.doesNotMatch(text, /Payment pending/)
})

test('the way an order was paid is said in the language of the merchant', () => {
  const transfer = (id, amount, more) => ({ id, method: 'Bank transfer', amount, ...more })
  const paid = { grand_total: 100, paid_amount: 100, payment_state: { key: 'paid', label: 'Paid' } }
  const once = readRail({ ...paid, payments: [transfer('a', 100)] })
  const twice = readRail({
    ...paid,
    paid_amount: 40,
    payments: [transfer('a', 40)],
    payment_state: { key: 'partly', label: 'Partly paid' },
  })
  for (const text of [once, twice]) {
    assert.match(text, /Virement/)
    assert.doesNotMatch(text, /Bank transfer/)
  }
})

test('an order sent to somebody else names them above the address, and the buyer stays the customer', () => {
  const sent = { grand_total: 80, needs_shipping: true, customer: 'Marie Rochat', shipping_address: '2 Gift Street\n1003 Lausanne' }
  const gift = readRail({ ...sent, recipient: 'Lou Berger' })

  assert.match(gift, /Ship to Lou Berger 2 Gift Street 1003 Lausanne/)
  assert.match(gift, /Marie Rochat/)
  assert.doesNotMatch(readRail(sent), /Lou Berger/)
})

test('an order that ships nothing keeps the address of its buyer, and shows no empty one', () => {
  const service = { grand_total: 80, needs_shipping: false, owes_no_delivery: true, customer: 'Marie Rochat' }

  const text = readRail({ ...service, shipping_address: '2 Gift Street\n1003 Lausanne' })
  assert.match(text, /Address 2 Gift Street 1003 Lausanne/)
  assert.doesNotMatch(text, /Ship to/)
  assert.doesNotMatch(readRail(service), /Address|Ship to/)
})
