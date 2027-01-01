//// Neoffice — added file (no upstream equivalent). Refund once a part of the order came back: what the window offers first,
//// what it leaves to a choice, and what it does not offer (commera/orders/refund_offer.py).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

const say = (text, args = []) => text.replace(/\{(\d+)\}/g, (_, i) => args[i])
const moneyIn = (amount, currency) => `${currency} ${amount.toFixed(2)}`

function openDialog(status) {
  const sent = []
  const RefundAmount = loadComponent('components/order/RefundAmount', { TextInput: shell, symbolFor: (currency) => currency, moneyIn, __: say })
  const RefundDialog = loadComponent('components/neo/OrderRefundDialog', {
    Button: shell,
    Dialog: shell,
    RefundAmount,
    toast: { success() {} },
    useMethodAction: () => ({ data: { payment_entry: 'PAY-1' } }),
    trySubmit: async (_action, values) => sent.push(values),
    moneyIn,
    __: say,
  })
  const base = { refundable_amount: 75.9, currency: 'CHF', precision: 2, version: 'v1', amount_refunded: 0 }
  const { root } = mount({
    render: () => Vue.h(RefundDialog, { open: true, orderId: 'SO-1', status: { ...base, ...status } }),
  })
  const all = (match) => {
    const found = []
    findNode(root, (node) => (match(node) && found.push(node), false))
    return found
  }
  return {
    sent,
    words: () => all((node) => node.type === 'text' || node.text).map((node) => node.text).join(' '),
    radios: () => all((node) => node.type === 'input' && node.props.type === 'radio'),
    refund: () => all((node) => node.type === 'button' && node.props.onClick).at(-1),
  }
}

const labelOf = (button) => button.children.map((child) => child.text).join('').trim()

async function choose(radio) {
  radio.props.onChange()
  await Vue.nextTick()
}

test('the credit note is what the window gives back, unless the whole order is chosen', async () => {
  const { sent, words, radios, refund } = openDialog({ came_back: 26.9, waits: null })
  assert.match(words(), /The credit note: CHF 26\.90/)
  assert.match(words(), /The whole order: CHF 75\.90/)
  assert.match(words(), /The customer keeps what did not come back/)
  assert.match(words(), /CHF 26\.90 goes back to the customer on SO-1/)
  assert.doesNotMatch(words(), /CHF 75\.90 goes back/)
  assert.equal(labelOf(refund()), 'Refund CHF 26.90')
  await refund().props.onClick()
  assert.deepEqual(sent, [{ order_id: 'SO-1', amount: 26.9, expected_version: 'v1' }])

  await choose(radios()[1])
  assert.deepEqual(radios().map((radio) => radio.props.checked), [false, true])
  assert.match(words(), /CHF 75\.90 goes back to the customer on SO-1/)
  assert.equal(labelOf(refund()), 'Refund CHF 75.90')
})

test('the whole order leaves only once it is chosen', async () => {
  const { sent, radios, refund } = openDialog({ came_back: 26.9, waits: null })
  await choose(radios()[1])
  await refund().props.onClick()
  assert.deepEqual(sent, [{ order_id: 'SO-1', amount: 75.9, expected_version: 'v1' }])
})

test('once the credit note is paid, the rest waits for somebody to choose it', async () => {
  const { sent, words, radios, refund } = openDialog({ came_back: 0, waits: null, refundable_amount: 49, amount_refunded: 26.9 })
  assert.match(words(), /All the rest of the order: CHF 49\.00/)
  assert.doesNotMatch(words(), /The credit note|goes back to the customer on/)
  assert.equal(refund().props.disabled, true)
  await refund().props.onClick()
  assert.deepEqual(sent, [])
  await choose(radios()[0])
  await refund().props.onClick()
  assert.deepEqual(sent, [{ order_id: 'SO-1', amount: 49, expected_version: 'v1' }])
})

test('what waits for a credit note is said, and not offered', async () => {
  const waits = 'Create the credit note on invoice INV-1 first.'
  const { words, radios, refund } = openDialog({ came_back: 66.9, waits })
  assert.equal(radios().length, 1)
  assert.match(words(), /CHF 9\.00 can still be given back\./)
  assert.match(words(), /INV-1/)
  assert.equal(labelOf(refund()), 'Refund CHF 66.90')
})

test('with nothing to give back before its credit note, there is no button to refuse', () => {
  const { words, radios, refund } = openDialog({ came_back: 0, waits: 'Create the credit note on invoice INV-1 first.', refundable_amount: 9 })
  assert.equal(radios().length, 0)
  assert.match(words(), /CHF 9\.00 can still be given back\. Create the credit note on invoice INV-1 first\./)
  assert.doesNotMatch(words(), /goes back to the customer/)
  assert.equal(labelOf(refund()), 'Keep the payment')
})

test('money given back by hand: the till is asked once an amount is chosen', async () => {
  const tills = { sessions: [], lacking: 'Counter' }
  const { words, radios } = openDialog({ came_back: 0, waits: null, manual: true, tills, amount_refunded: 26.9 })
  assert.doesNotMatch(words(), /From which till/)
  await choose(radios()[0])
  assert.match(words(), /From which till/)
  assert.match(words(), /Only record this after returning CHF 75\.90/)
})
