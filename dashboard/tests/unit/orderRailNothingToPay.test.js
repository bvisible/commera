//// Neoffice — added file (no upstream equivalent): the payment card of an order that asked for nothing.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { emailBreakParts, orderDueAmount, whenTime } from '../../src/components/order/fulfilmentView.js'
import { loadComponent, mount, shell } from '../helpers/mountVue.js'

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
    __: (text) => text,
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
