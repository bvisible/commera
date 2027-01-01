//// Neoffice — added file (no upstream equivalent). Refund on the order, when a provider already gave the money back.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

// The amount field: what a person types there.
const field = {
  props: ['modelValue', 'label'],
  emits: ['update:modelValue'],
  setup: (props, { emit }) => () => Vue.h('input', { label: props.label, onInput: (typed) => emit('update:modelValue', typed) }),
}

function openDialog(status) {
  const sent = []
  const words = {
    moneyIn: (amount, currency) => `${currency} ${amount.toFixed(2)}`,
    __: (text, args = []) => text.replace(/\{(\d+)\}/g, (_, i) => args[i]),
  }
  const RefundDialog = loadComponent('components/neo/OrderRefundDialog', {
    ...words,
    Button: shell,
    Dialog: shell,
    RefundAmount: loadComponent('components/order/RefundAmount', { ...words, TextInput: field, symbolFor: (currency) => currency }),
    toast: { success() {} },
    useMethodAction: () => ({ data: { payment_entry: 'PAY-1' } }),
    trySubmit: async (_action, values) => sent.push(values),
  })
  const base = { refundable_amount: 60, currency: 'CHF', precision: 2, version: 'v1', amount_refunded: 60 }
  const { root } = mount({
    render: () => Vue.h(RefundDialog, { open: true, orderId: 'SO-1', status: { ...base, ...status } }),
  })
  const read = () => {
    const buttons = []
    let words = ''
    findNode(root, (node) => {
      if (node.type === 'button' && node.props.onClick) buttons.push(node)
      words += `${node.text} `
      return false
    })
    return { words, buttons }
  }
  return { sent, root, read, ...read() }
}

const labelOf = (button) => button.children.map((child) => child.text).join('').trim()

test('money a provider already gave back is written down, and nothing says it is sent', async () => {
  const { words, buttons, sent } = openDialog({ sent_by: 'PayPal', warning: 'PAY-9 already shows a payment' })
  assert.match(words, /PayPal already gave CHF 60\.00 back to the customer/)
  assert.match(words, /PAY-9 already shows a payment/)
  assert.doesNotMatch(words, /goes back to the customer|has already been refunded|Keep the payment/)
  await buttons.find((button) => labelOf(button) === 'Write it in the books').props.onClick()
  assert.deepEqual(sent, [{ order_id: 'SO-1', amount: 60, expected_version: 'v1' }])
})

test('an ordinary refund keeps its words', () => {
  const { words, buttons } = openDialog({})
  assert.match(words, /CHF 60\.00 goes back to the customer on SO-1/)
  assert.match(words, /has already been refunded/)
  assert.deepEqual(buttons.map(labelOf), ['Keep the payment', 'Refund CHF 60.00'])
})

test('the amount a provider does not say is the one the person read there', async () => {
  const { words, root, read, sent } = openDialog({ sent_by: 'Payrexx', ask_amount: true })
  assert.match(words, /Payrexx gave money back to the customer without saying how much/)
  assert.doesNotMatch(words, /already gave CHF|goes back to the customer on/)
  const input = findNode(root, (node) => node.type === 'input')
  assert.equal(input.props.label, 'Amount given back')
  const write = () => read().buttons.find((button) => labelOf(button) === 'Write it in the books')
  for (const typed of ['', '0', '-5', '60.01']) {
    input.props.onInput(typed)
    await Vue.nextTick()
    await write().props.onClick()
    assert.deepEqual(sent, [], `« ${typed} » is not written`)
  }
  input.props.onInput('20')
  await Vue.nextTick()
  await write().props.onClick()
  assert.deepEqual(sent, [{ order_id: 'SO-1', amount: 20, expected_version: 'v1' }])
})
