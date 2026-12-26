//// Neoffice — added file (no upstream equivalent). « Payment received » on the desk's Payment Request: one button, though the
//// old shop draws the same one, and the amount said before it is booked.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

const script = readFileSync(new URL('../../../commera/public/js/extends/payment_request.js', import.meta.url), 'utf8')
const TRANSFER = 'Transfer Before Shipping'

/** The form as Frappe draws it: the old shop's button is there before ours. */
async function openForm({ mode = TRANSFER, answer } = {}) {
  const buttons = { 'Payment received': 'old shop' }
  const said = { calls: [], confirm: null, dialog: null }
  let refresh
  const frm = {
    doc: { name: 'PR-1', docstatus: 1, status: 'Requested', reference_doctype: 'Sales Order', reference_name: 'SO-1' },
    remove_custom_button: (label) => delete buttons[label],
    add_custom_button: (label, action) => {
      buttons[label] ??= action
      return { addClass() {} }
    },
    reload_doc() {},
  }
  class Dialog {
    constructor(options) {
      said.dialog = options
    }
    show() {}
    hide() {}
  }
  vm.runInNewContext(script, {
    __: (text, values = []) => text.replace(/\{(\d)\}/g, (_match, at) => values[at]),
    format_currency: (amount, currency) => `${currency} ${amount.toFixed(2)}`,
    frappe: {
      boot: { versions: { webshop: '15.0.0' } },
      ui: { Dialog, form: { on: (_doctype, events) => ({ refresh } = events) } },
      db: { get_value: async () => ({ message: { custom_ecommerce_payment_mode: mode } }) },
      datetime: { str_to_user: (day) => day },
      utils: { escape_html: (text) => text },
      call: async (request) => {
        said.calls.push(request)
        return { message: answer }
      },
      confirm: (text, yes) => (said.confirm = { text, yes }),
      show_alert() {},
    },
  })
  refresh(frm)
  await new Promise(setImmediate)
  return { buttons, said }
}

test("the shop's own button takes the place of the old shop's", async () => {
  const { buttons } = await openForm()
  assert.deepEqual(Object.keys(buttons), ['Payment received'])
  assert.equal(typeof buttons['Payment received'], 'function')
})

test('an order of another kind keeps the button it had', async () => {
  const { buttons } = await openForm({ mode: null })
  assert.equal(buttons['Payment received'], 'old shop')
})

test('the amount asked is said before it is booked', async () => {
  const { buttons, said } = await openForm({ answer: { due: 100, currency: 'CHF', early_discount: null } })
  buttons['Payment received']()
  await new Promise(setImmediate)
  assert.match(said.confirm.text, /CHF 100\.00/)
  said.confirm.yes()
  assert.deepEqual({ ...said.calls.at(-1).args }, { payment_request: 'PR-1' })
})

test('while a discount runs, each amount has its button and books itself', async () => {
  const answer = { due: 300, currency: 'CHF', early_discount: { amount: 294, until: '2026-12-31' } }
  const { buttons, said } = await openForm({ answer })
  buttons['Payment received']()
  await new Promise(setImmediate)
  assert.equal(said.dialog.primary_action_label, 'Received CHF 300.00')
  assert.equal(said.dialog.secondary_action_label, 'Received CHF 294.00')
  said.dialog.secondary_action()
  assert.equal(said.calls.at(-1).args.amount, 294)
  said.dialog.primary_action()
  assert.equal(said.calls.at(-1).args.amount, 300)
})
