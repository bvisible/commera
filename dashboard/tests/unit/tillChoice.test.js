//// Neoffice — added file (no upstream equivalent): the windows that take or give back money at the counter never guess for the merchant.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import * as cashTender from '../../src/components/neo/cashTender.js'
import * as earlyDiscount from '../../src/components/order/earlyDiscount.js'
import * as pickupView from '../../src/components/order/pickupView.js'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

const __ = (text, args) => text.replace(/\{(\d+)\}/g, (_, index) => String(args?.[index] ?? ''))
const settle = () => new Promise((resolve) => setTimeout(resolve))
const textOf = (node) => node.text + node.children.map(textOf).join('')
const buttonOf = (root, label) => findNode(root, (node) => node.type === 'button' && textOf(node).trim() === label)

const session = (name, extra = {}) => ({ name, till: `Till ${name}`, is_mine: false, modes: { cash: ['Cash'], card: [], twint: [] }, ...extra })

function openRefund(tills) {
  const sent = []
  const picks = {}
  const RefundDialog = loadComponent('components/neo/OrderRefundDialog', {
    Button: shell,
    Dialog: shell,
    RefundAmount: loadComponent('components/order/RefundAmount', { TextInput: shell, moneyIn: String, symbolFor: String, __ }),
    noTillText: pickupView.noTillText,
    TillPicks: {
      props: ['session'],
      emits: ['update:session'],
      setup(props, { emit }) {
        picks.choose = (value) => emit('update:session', value)
        picks.shown = () => props.session
        return () => Vue.h('div')
      },
    },
    toast: { success() {} },
    useMethodAction: () => ({ data: { payment_entry: 'ACC-PAY-0001' } }),
    trySubmit: async (_action, args) => sent.push(args),
    moneyIn: String,
    __,
  })
  const status = { can_refund: true, manual: true, refundable_amount: 62, version: 'v1', tills }
  const { root } = mount({ render: () => Vue.h(RefundDialog, { open: true, orderId: 'ORD-1', status }) })
  return { sent, picks, button: () => buttonOf(root, 'Record refund'), text: () => textOf(root) }
}

test('money given back waits for a drawer to be chosen when several are open, and « none » is a choice', async () => {
  const { sent, picks, button } = openRefund({ sessions: [session('A'), session('B')], session: null })
  assert.equal(picks.shown(), null)
  assert.equal(button().props.disabled, true)
  button().props.onClick()
  await settle()
  assert.deepEqual(sent, [])

  picks.choose('')
  await settle()
  assert.equal(button().props.disabled, false)
  button().props.onClick()
  await settle()
  assert.deepEqual([sent[0].till_session, sent[0].tills_shown], [undefined, '["A","B"]'])
})

test('the drawer the server names is chosen from the start, and no open drawer asks nothing', () => {
  assert.equal(openRefund({ sessions: [session('A')], session: 'A' }).button().props.disabled, false)
  assert.equal(openRefund({ sessions: [], session: null }).button().props.disabled, false)
})

test('money given back outside a till says why: none is open, a colleague holds it, or hers does not take that mode', () => {
  const say = (tills) => openRefund({ sessions: [], session: null, others: 0, lacking: null, ...tills }).text()
  assert.match(say({}), /No open till/)
  assert.match(say({ others: 1 }), /belongs to another account/)
  assert.match(say({ others: 2 }), /2 tills are open under other accounts/)
  assert.match(say({ others: 1, lacking: 'Till A' }), /The till Till A does not take this method/)
})

const drawer = { setup: (_props, { slots }) => () => Vue.h('div', [slots.default?.(), slots.rail?.()]) }

function openHandOver({ paysThere = true, early_discount = null, amount_due = 62, pkg = { id: 'DN-1', lines: [], created_at: '' }, counters }) {
  const asked = []
  const events = []
  const choices = {}
  const answers = [...counters]
  const field = (name) => ({
    props: ['modelValue'],
    emits: ['update:modelValue'],
    setup(props, { emit }) {
      choices[name] = { read: () => props.modelValue, write: (value) => emit('update:modelValue', value) }
      return () => Vue.h('div')
    },
  })
  const HandOver = loadComponent('components/order/HandOverDrawer', {
    ...cashTender,
    ...earlyDiscount,
    ...pickupView,
    EarlyDiscountChoice: field('discounted'),
    Button: shell,
    Select: shell,
    Skeleton: shell,
    TabButtons: field('method'),
    TextInput: field('amount'),
    CashTender: shell,
    NeoDrawer: drawer,
    TillPicks: shell,
    PickupLines: shell,
    createAdminCaller: () => ({
      attempt: async (method, params) => {
        asked.push([method, params])
        return method === 'neo_pickup.get_counter' ? { data: answers.length > 1 ? answers.shift() : answers[0] } : { error: new Error('no') }
      },
    }),
    newRequestKey: () => 'key',
    wasAborted: () => false,
    errorMessage: (error) => error?.message ?? '',
    bareMoney: String,
    fullMoney: String,
    whenTime: String,
    __,
  })
  const order = { name: 'ORD-1', customer: 'Lou', pickup: { pays_there: paysThere }, amount_due, early_discount }
  const props = Vue.reactive({ open: true, order, pkg, itemsByDetail: {} })
  const { root } = mount({ render: () => Vue.h(HandOver, { ...props, onStale: () => events.push('stale') }) })
  return { asked, events, choices, props, button: (label) => buttonOf(root, label), text: () => textOf(root) }
}

const counter = (due, extra = {}) => ({
  currency: 'CHF',
  total: 62,
  due,
  to_collect: due,
  can_collect: true,
  tills: { sessions: [], others: 0, modes: { cash: ['Cash'], card: ['Card'], twint: [] } },
  ...extra,
})

test('goods bought on account leave without money unless the merchant says otherwise', async () => {
  const onAccount = openHandOver({ paysThere: false, counters: [counter(62)] })
  await settle()
  assert.equal(onAccount.choices.method.read(), 'later')

  const inStore = openHandOver({ counters: [counter(62)] })
  await settle()
  assert.equal(inStore.choices.method.read(), 'cash')
})

test('a refused payment keeps what was typed while the order still asks that much, and the page is read again', async () => {
  const { choices, events, button } = openHandOver({ pkg: null, counters: [counter(62), counter(50), counter(10)] })
  await settle()
  assert.equal(choices.amount.read(), '62.00')
  choices.method.write('card')
  choices.amount.write('20')
  await settle()

  button('Collect 20').props.onClick()
  await settle()
  assert.deepEqual([choices.amount.read(), events], ['20', ['stale']])

  button('Collect 20').props.onClick()
  await settle()
  assert.equal(choices.amount.read(), '10.00')
})

test('the amount less the discount fills the field in one click, and the window says nothing is left', async () => {
  const early_discount = { amount: 60.76, discount: 1.24, percent: 2, until: '2020-01-04' }
  const { asked, choices, button, text } = openHandOver({ pkg: null, early_discount, counters: [counter(62)] })
  await settle()
  assert.equal(choices.amount.read(), '62.00')
  choices.method.write('card')
  choices.amount.write('60')
  await settle()
  assert.match(text(), /Left to pay after this/)

  choices.discounted.write('60.76')
  await settle()
  assert.doesNotMatch(text(), /Left to pay after this/)
  button('Collect 60.76').props.onClick()
  await settle()
  assert.equal(asked.find(([method]) => method === 'fulfilment.record_payment')[1].amount, 60.76)
})

test('a window opened on goods never turns into a payment alone when the page behind it changes', async () => {
  const { asked, choices, props, button } = openHandOver({ counters: [counter(62)] })
  await settle()
  choices.method.write('card')
  await settle()
  props.pkg = null
  await settle()

  button('Collect and hand over').props.onClick()
  await settle()
  const [method, params] = asked.find(([name]) => name !== 'neo_pickup.get_counter')
  assert.deepEqual([method, params.delivery_note], ['neo_pickup.hand_over_pickup', 'DN-1'])
})
