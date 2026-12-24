//// Neoffice — added file (no upstream equivalent). What an order says when no payment of its invoice does.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { orderCountLine } from '../../src/components/customer/customerView.js'
import { deriveOrderPaymentBadge } from '../../src/components/order/fulfilmentView.js'

test('orders a gift card paid bring in no money, and are paid', () => {
  const customer = { orders: 2, spent: 0, refunded_orders: 0 }
  assert.equal(orderCountLine({ ...customer, paid_by_card: 1 }), '2 orders')
  assert.equal(orderCountLine({ ...customer, paid_by_card: 0 }), '2 orders · none paid')
})

test('an unpaid order whose goods all came back asks for no money', () => {
  const order = { state: { key: 'returned' }, grand_total: 1000, paid_amount: 0, amount_due: 0 }
  assert.deepEqual(deriveOrderPaymentBadge({ ...order, payment_state: { key: 'not_charged', label: 'Not charged' } }), {
    label: 'Not charged',
    theme: 'gray',
  })
})
