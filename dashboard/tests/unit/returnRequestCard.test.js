//// Neoffice — added file (no upstream equivalent). The card of a return or an exchange on its order, and the window of the answer.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import * as helpers from '../../src/components/order/returnRequest.js'
import { erpnextLink } from '../../src/data/erpnext.js'
import { orderRoute } from '../../src/ia/routes.js'
import { findNode, loadComponent, mount } from '../helpers/mountVue.js'

const { h, nextTick, ref } = Vue
const fill = (text, values = []) => text.replace(/\{(\d)\}/g, (_, place) => values?.[place])
const words = (node) => [node.text, ...node.children.map(words)].filter(Boolean).join(' ')
const button = { props: ['label', 'variant', 'route', 'href', 'loading'], render() { return h('button', { ...this.$attrs, label: this.label, variant: this.variant, route: this.route, href: this.href }, this.label) } }
const row = { props: ['item', 'qty', 'note'], render() { return h('row', [this.item.title, ` × ${this.qty} `, this.note]) } }

const exchange = {
  name: 'RET-2026-00007', status: 'requested', wish: 'exchange', paid_by: 'shop', label_kind: 'swiss_post', label_choices: ['swiss_post', 'own', 'none'], can_exchange: true,
  person: 'Camille Vuille', asked_on: '2026-03-19 18:20:00', word: 'The handle is split.', photos: ['/private/files/mug.jpg'], may_answer: true, in_desk: true,
  exchange_leaves: 'after', exchange: null, steps: [], desk_record: null,
  lines: [{ so_detail: 'l1', title: 'Stoneware mug', qty: 1, reason: 'Damaged on arrival', exchange: { from_label: 'Sage', to_label: 'Sage', is_same: true, stock: 6 } }],
}
const kept = { order: 'CMD-2026-0461', is_reserved: true, is_settled: true, shipped_on: null }
const waiting = { ...kept, is_settled: false }
const back = { ...exchange, status: 'received', exchange: kept, desk_record: 'RET-00012', steps: ['asked', 'accepted', 'back', 'sent'].map((key) => ({ key, on: key === 'sent' ? null : '2026-03-20 11:35:00', note: '' })) }

function openCard(request, more = {}) {
  const heard = []
  const Card = loadComponent('components/order/ReturnRequestCard', { ...helpers, Button: button, FulfilmentItemRow: row, Thumb: { render: () => null }, erpnextLink, orderRoute, __: fill })
  const listen = Object.fromEntries(['accept', 'change', 'refuse', 'receive'].map((name) => [`on${name[0].toUpperCase()}${name.slice(1)}`, () => heard.push(name)]))
  const { root } = mount({ render: () => h(Card, { request, itemsByDetail: {}, ...more, ...listen }) })
  const buttons = []
  findNode(root, (node) => (node.type === 'button' && buttons.push(node), false))
  return { heard, text: words(root), labels: buttons.map((node) => node.props.label), press: (label) => buttons.find((node) => node.props.label === label).props.onClick(), button: (label) => buttons.find((node) => node.props.label === label) }
}

test('an exchange asked says what for what, the word, who pays, what waits, and its three answers', () => {
  const card = openCard(exchange)
  for (const said of ['Camille Vuille asks for an exchange', 'Sage', 'The same one, new', 'Damaged on arrival · 6 in stock', '“The handle is split.”', 'Return paid by you.', 'It leaves once the first one is back.']) {
    assert.ok(card.text.includes(said), said)
  }
  assert.deepEqual(card.labels, ['Refuse', 'Change', 'Accept the exchange'])
  for (const label of card.labels) card.press(label)
  assert.deepEqual(card.heard, ['refuse', 'change', 'accept'])
})

test('a refund keeps the card with its own words: the item, its number, no exchange', () => {
  const card = openCard({ ...exchange, wish: 'refund', paid_by: 'customer', lines: [{ ...exchange.lines[0], qty: 2, exchange: null }] })
  assert.ok(card.text.includes('Stoneware mug  × 2  Reason: Damaged on arrival'))
  assert.ok(card.text.includes('Return paid by the customer.'))
  assert.doesNotMatch(card.text, /reserved|exchange/i)
  assert.deepEqual(card.labels, ['Refuse', 'Change', 'Accept the return'])
})

test('an exchange sold out meanwhile is not accepted as it is: the refund is offered in the window', () => {
  const card = openCard({ ...exchange, lines: [{ ...exchange.lines[0], exchange: { ...exchange.lines[0].exchange, stock: 0 } }] })
  assert.ok(card.text.includes('Offer a refund instead.'))
  assert.deepEqual(card.labels, ['Refuse', 'Change'])
  assert.equal(card.button('Change').props.variant, 'solid')
})

test('an accepted request waits for the goods, and an exchange sent at once offers its parcel first', () => {
  assert.deepEqual(openCard({ ...exchange, status: 'accepted', exchange: waiting }).labels, ['Refuse', 'Change', 'Receive the return'])
  assert.deepEqual(openCard({ ...exchange, status: 'accepted', exchange: waiting, in_desk: false }).labels, ['Refuse', 'Change'])
  assert.deepEqual(openCard({ ...exchange, wish: 'refund', status: 'accepted' }).labels, ['Refuse', 'Receive the return'])
  const atOnce = openCard({ ...exchange, status: 'accepted', exchange: waiting, exchange_leaves: 'at_once' })
  assert.deepEqual(atOnce.labels, ['Refuse', 'Change', 'Receive the return', 'Prepare the shipment'])
  assert.deepEqual(['Change', 'Receive the return'].map((label) => atOnce.button(label).props.variant), ['subtle', 'subtle'])
  atOnce.press('Change')
  assert.deepEqual(atOnce.heard, ['change'])
})

test('once the new item has left, the store may only say that the first one never came back', () => {
  const left = openCard({ ...exchange, status: 'accepted', exchange_leaves: 'at_once', exchange: { ...waiting, shipped_on: '2026-03-21' } })
  assert.deepEqual(left.labels, ['It never came back', 'Receive the return'])
  left.press('It never came back')
  assert.deepEqual(left.heard, ['refuse'])
})

test('an item back whose books are not settled may still be refunded, and only then', () => {
  assert.deepEqual(openCard({ ...back, exchange: waiting }).labels, ['Change', 'See the return', 'Prepare the shipment'])
  assert.deepEqual(openCard({ ...back, exchange: waiting, may_answer: false }).labels, ['See the return', 'Prepare the shipment'])
})

test('an item that is back shows the four steps, the return in the ERP and the order to send', () => {
  const card = openCard(back)
  for (const said of ['Exchange: the item is back', 'Requested', 'Accepted', 'Back', 'Sent', 'Order CMD-2026-0461, nothing to pay · reserved', 'one settled by the other']) {
    assert.ok(card.text.includes(said), said)
  }
  assert.doesNotMatch(card.text, /The handle is split|Return paid by/)
  assert.deepEqual(card.labels, ['See the return', 'Prepare the shipment'])
  assert.equal(card.button('See the return').props.href, '/app/customer-return/RET-00012')
  assert.equal(card.button('Prepare the shipment').props.route, '/orders/CMD-2026-0461')
})

test('who may not answer reads the request without its buttons', () => {
  assert.deepEqual(openCard({ ...exchange, may_answer: false }).labels, [])
})

test('what the server refused is said in the card, and a label that failed is still said after a reload', () => {
  assert.ok(openCard(exchange, { refusal: 'The mug is sold out.' }).text.includes('The mug is sold out.'))
  assert.ok(openCard({ ...exchange, status: 'accepted', exchange: kept, label_error: 'Swiss Post refuses this label.' }).text.includes('Swiss Post refuses this label.'))
})

// ---- The window ----

const choice = {
  props: ['options', 'modelValue'],
  emits: ['update:modelValue'],
  render() {
    return h('choice', { ...this.$attrs }, this.options.map(({ label, value }) => h('option', { chosen: this.modelValue === value, onClick: () => this.$emit('update:modelValue', value) }, label)))
  },
}
const area = { props: ['modelValue'], emits: ['update:modelValue'], render() { return h('textarea', { write: (value) => this.$emit('update:modelValue', value) }) } }
const frame = {
  props: ['eyebrow', 'title', 'action', 'beforeClose'],
  emits: ['submit'],
  render() {
    return h('frame', { title: this.title, eyebrow: this.eyebrow, action: this.action, leave: this.beforeClose, send: () => this.$emit('submit') }, this.$slots.default?.())
  },
}

function openWindow(request, more = {}) {
  const answers = []
  const asked = ref({ request, open: true, ...more })
  const Dialog = loadComponent('components/order/ReturnAnswerDialog', { ...helpers, NeoQuestion: frame, TabButtons: choice, Textarea: area, __: fill, confirmLeave: async () => 'asked' })
  const { root } = mount({ render: () => h(Dialog, { ...asked.value, onAnswer: (answer) => answers.push(answer) }) })
  const find = (type, text = '') => findNode(root, (node) => node.type === type && words(node).includes(text))
  return { answers, asked, find, window: find('frame'), text: () => words(root), press: (label) => find('option', label).props.onClick() }
}

test('the window offers what the store can do, and the label only while the shop pays', async () => {
  const view = openWindow(exchange)
  assert.equal(view.window.props.eyebrow, 'Camille Vuille · Stoneware mug')
  assert.equal(view.window.props.action, 'Accept the exchange')
  for (const said of ['You offer', 'The return is paid by', 'The label', 'Swiss Post', 'My PDF', 'A word for Camille Vuille']) assert.ok(view.text().includes(said), said)

  view.press('The customer')
  view.press('The refund')
  await nextTick()
  assert.ok(!view.text().includes('The label'))
  assert.equal(view.window.props.action, 'Accept the return')
  view.find('textarea').props.write(' Sorry. ')
  view.window.props.send()
  assert.deepEqual(view.answers, [{ accepted: 1, wish: 'refund', paid_by: 'customer', label_kind: 'none', word: 'Sorry.' }])
})

test('a choice the store does not have is not shown', () => {
  const view = openWindow({ ...exchange, wish: 'refund', can_exchange: false, label_choices: ['none'] })
  assert.doesNotMatch(view.text(), /You offer|The label|Swiss Post|sold out/)
})

test('an item sold out meanwhile leaves the refund, says why, and keeps the word already written', async () => {
  const view = openWindow(exchange, { refusal: 'The mug is sold out.' })
  view.find('textarea').props.write('Sorry.')
  view.asked.value = { ...view.asked.value, request: { ...exchange, can_exchange: false } }
  await nextTick()
  assert.ok(view.text().includes('The mug is sold out.'))
  assert.ok(view.text().includes('Offer a refund instead.'))
  view.window.props.send()
  assert.equal(view.answers[0].wish, 'refund')
  assert.equal(view.answers[0].word, 'Sorry.')
})

test('a refusal asks for a word alone, and a word written is not lost by closing', async () => {
  const view = openWindow(exchange, { refuses: true })
  assert.doesNotMatch(view.text(), /You offer|paid by/)
  assert.equal(view.window.props.action, 'Refuse the exchange')
  assert.equal(view.window.props.leave(), true)
  view.find('textarea').props.write('The item was used.')
  assert.equal(await view.window.props.leave(), 'asked')
  view.window.props.send()
  assert.deepEqual(view.answers, [{ accepted: 0, word: 'The item was used.' }])
})

test('an accepted exchange is only given up for the money: no payer and no label to choose again', () => {
  const view = openWindow({ ...exchange, status: 'accepted', exchange: waiting })
  assert.doesNotMatch(view.text(), /You offer|paid by|The label|sold out/)
  assert.ok(view.text().includes('The new item goes back on sale, and the buyer is refunded once the first one is back.'))
  assert.equal(view.window.props.action, 'Refund instead')
  view.find('textarea').props.write(' Sorry. ')
  view.window.props.send()
  assert.deepEqual(view.answers, [{ accepted: 1, wish: 'refund', word: 'Sorry.' }])
})

test('closing an exchange whose new item has left says who owes it, and from which order it is billed', () => {
  const view = openWindow({ ...exchange, status: 'accepted', exchange: { ...waiting, shipped_on: '2026-03-21' } }, { refuses: true })
  assert.ok(view.text().includes('The new item has left and its buyer now owes it: write its invoice from order CMD-2026-0461.'))
  assert.equal(view.window.props.action, 'Close the exchange')
  view.window.props.send()
  assert.deepEqual(view.answers, [{ accepted: 0, word: '' }])
  assert.doesNotMatch(openWindow(exchange, { refuses: true }).text(), /owes/)
})

test('the order of an exchange says which order it comes from, and that nothing is due', () => {
  const ExchangeOf = loadComponent('components/order/ExchangeOf', { orderRoute, __: fill })
  const say = (props) => words(mount({ render: () => h(ExchangeOf, { order: 'CMD-2026-0424', ...props }) }).root)
  assert.match(say({ due: 0 }), /Exchange of order CMD-2026-0424.*nothing to pay/s)
  // The exchange was closed after the item had left: its buyer owes it.
  assert.doesNotMatch(say({ due: 18 }), /nothing to pay/)
})
