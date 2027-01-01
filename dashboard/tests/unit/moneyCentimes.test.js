//// Neoffice — added file (no upstream equivalent): the refund window and the orders list show the centimes.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as Vue from 'vue'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

// The boot payload of a Swiss shop: the symbol first and no space, apostrophes between the thousands.
Object.assign(globalThis, {
  lang: 'fr',
  currency: 'CHF',
  number_format: "#'###.##",
  currency_symbols: { CHF: 'CHF' },
  money_formats: { CHF: { precision: 2, fraction_precision: 2 } },
  date_formats: {},
})
const format = await import('../../src/data/format.js')

// What a screen writes an amount with is what it imports from data/format, under the name it gives it there.
// The test hands the screen those very functions, so it follows the import and not a copy of it.
function moneyFunctionsOf(screen) {
  const source = readFileSync(new URL(`../../src/${screen}.vue`, import.meta.url), 'utf8')
  const [, names] = source.match(/import \{([^}]+)\} from '(?:\.\.\/)+data\/format'/)
  return Object.fromEntries(
    names.split(',').map((part) => part.trim()).filter(Boolean).map((part) => {
      const [name, local = name] = part.split(/\s+as\s+/)
      return [local, format[name]]
    }),
  )
}

const textOf = (node) => node.text + node.children.map(textOf).join('')
const settle = () => new Promise((resolve) => setTimeout(resolve))

function openRefundDialog(status) {
  const toasts = []
  const sent = []
  const refundAction = { data: { payment_entry: 'ACC-PAY-0001' } }
  const __ = (text, args = []) => text.replace(/\{(\d+)\}/g, (_, index) => String(args[index] ?? ''))
  const RefundDialog = loadComponent('components/neo/OrderRefundDialog', {
    ...moneyFunctionsOf('components/neo/OrderRefundDialog'),
    Button: shell,
    Dialog: shell,
    RefundAmount: loadComponent('components/order/RefundAmount', {
      ...moneyFunctionsOf('components/order/RefundAmount'),
      TextInput: shell,
      __,
    }),
    toast: { success: (message) => toasts.push(message) },
    useMethodAction: () => refundAction,
    trySubmit: async (_action, args) => {
      sent.push(args)
      return true
    },
    __,
  })
  const { root } = mount({
    render: () => Vue.h(RefundDialog, { open: true, orderId: 'ORD-0001', status }),
  })
  return { root, toasts, sent }
}

test('the refund window reads the refundable amount to the centime', () => {
  const { root } = openRefundDialog({ can_refund: true, refundable_amount: 26.9, amount_refunded: 3.55 })
  const text = textOf(root)

  assert.match(text, /CHF26\.90 goes back to the customer on ORD-0001/)
  assert.match(text, /CHF3\.55 has already been refunded/)
  assert.match(text, /Refund CHF26\.90/)
  assert.doesNotMatch(text, /CHF27(?![\d.])/)
})

test('the refund sends the amount the window reads and the state it was read in', async () => {
  const { root, toasts, sent } = openRefundDialog({ can_refund: true, refundable_amount: 26.9, version: 'v1' })

  findNode(root, (node) => node.type === 'button' && textOf(node).trim() === 'Refund CHF26.90').props.onClick()
  await settle()

  assert.deepEqual(sent, [{ order_id: 'ORD-0001', amount: 26.9, expected_version: 'v1' }])
  assert.deepEqual(toasts, ['Refund recorded for CHF26.90'])
})

test('a round amount keeps its short form', () => {
  const { root } = openRefundDialog({ can_refund: true, refundable_amount: 27 })

  assert.match(textOf(root), /Refund CHF27(?![\d.])/)
})

test('the orders list writes the total of an order to the centime', () => {
  const { moneyIn } = moneyFunctionsOf('pages/Orders')

  assert.equal(moneyIn(26.9, 'CHF'), 'CHF26.90')
  assert.equal(moneyIn(1234.5, 'CHF'), "CHF1'234.50")
  assert.equal(moneyIn(27, 'CHF'), 'CHF27')
})

test('the Total column of the orders list writes each total with that function', () => {
  const source = readFileSync(new URL('../../src/pages/Orders.vue', import.meta.url), 'utf8')

  assert.match(source, /\{\{\s*moneyIn\(item\.total, item\.currency\)\s*\}\}/)
})
