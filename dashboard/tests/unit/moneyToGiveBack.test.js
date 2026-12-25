//// Neoffice — added file (no upstream equivalent): the money of a cancelled order, on the home and on the order; who a gift is for.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { moneyToGiveBack } from '../../src/components/home/moneyToGiveBack.js'
import { fullMoney } from '../../src/data/format.js'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

const plain = (text) => text.replaceAll('\u00a0', ' ').replaceAll('\u202f', ' ')
const words = (node) => [node.text, ...node.children.map(words)].filter(Boolean).join(' ')
const fill = (text, values = []) => text.replace(/\{(\d)\}/g, (_, index) => values[index])
const order = (name, amount) => ({ name, amount, currency: 'CHF', customer: 'Marie Rochat' })

test('the home has one line per cancelled order, each leading to its order', () => {
  const rows = moneyToGiveBack({ orders: [order('SO-1', 18), order('SO/2', 18)], more: false })

  assert.deepEqual(rows.map((row) => row.to), ['/orders/SO-1', '/orders/SO%2F2'])
  assert.match(plain(rows[0].title), /18\.00.* to give back to Marie Rochat$/)
  assert.equal(rows[0].note, 'Cancelled order SO-1')
  assert.ok(rows.every((row) => row.count))
})

test('it says when there are more than it lists, and nothing when all is settled', () => {
  assert.equal(moneyToGiveBack({ orders: [order('SO-1', 18)], more: true }).at(-1).to, '/orders?tab=closed')
  assert.deepEqual(moneyToGiveBack({ orders: [], more: false }), [])
  assert.deepEqual(moneyToGiveBack(undefined), [])
})

test('the order says how much and to whom, and its button opens the refund', () => {
  const banner = loadComponent('components/order/MoneyToGiveBack', { Button: shell, fullMoney, __: fill })
  let opened = 0
  const { root } = mount({
    render: () => Vue.h(banner, { amount: 18, currency: 'CHF', customer: 'Marie Rochat', onRefund: () => (opened += 1) }),
  })

  assert.match(plain(words(root)), /This order is cancelled: .*18\.00.* to give back to Marie Rochat\./)
  findNode(root, (node) => node.type === 'button').props.onClick()
  assert.equal(opened, 1)
  assert.doesNotMatch(words(root), /may already have given it back/)
})

test('a payment out the accountant wrote is named, so that nobody sends the money twice', () => {
  const banner = loadComponent('components/order/MoneyToGiveBack', { Button: shell, fullMoney, __: fill })
  const { root } = mount({ render: () => Vue.h(banner, { amount: 18, currency: 'CHF', payout: 'ACC-PAY-7' }) })

  assert.match(words(root), /ACC-PAY-7 may already have given it back/)
})
