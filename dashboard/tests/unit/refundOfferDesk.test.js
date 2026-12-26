//// Neoffice — added file (no upstream equivalent). « Refund » on the desk's Sales Order once a part of it came back: the
//// credit note first, the whole order when it is ticked, and no amount the refund would refuse.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

const read = (name) => readFileSync(new URL(`../../../commera/public/js/extends/${name}.js`, import.meta.url), 'utf8')
// As Frappe runs them: the scripts of one form are one text.
const script = `${read('sales_order')}\n${read('refund_offer')}`
const base = { can_refund: true, can_record_payment: true, currency: 'CHF', precision: 2, version: 'v1', amount_refunded: 0, refundable_amount: 75.9 }

async function openRefund(status) {
  const said = { calls: [], messages: [], confirm: null, dialog: null }
  const buttons = {}
  let refresh
  const frm = {
    doc: { name: 'SO-1', docstatus: 1, net_total: 70, total: 75.9, grand_total: 75.9, total_taxes_and_charges: 5.9 },
    clear_custom_buttons() {},
    set_intro() {},
    add_custom_button: (label, action) => (buttons[label] = action),
    reload_doc() {},
  }
  class Dialog {
    constructor(options) {
      said.dialog = this
      Object.assign(this, options, { hidden: false, values: {} })
      for (const field of options.fields) if (field.fieldname) this.values[field.fieldname] = field.default
    }
    field(name) {
      return this.fields.find((field) => field.fieldname === name)
    }
    get_value(name) {
      return this.values[name]
    }
    set_value(name, value) {
      this.values[name] = value
      this.field(name).change?.()
    }
    set_df_property(name, property, value) {
      this.field(name)[property] = value
    }
    show() {}
    hide() {
      this.hidden = true
    }
    accept() {
      this.primary_action({ ...this.values })
    }
  }
  vm.runInNewContext(script, {
    __: (text, values = []) => text.replace(/\{(\d)\}/g, (_match, at) => values[at]),
    format_currency: (amount, currency) => `${currency} ${amount.toFixed(2)}`,
    frappe: {
      ui: { Dialog, form: { on: (_doctype, events) => ({ refresh } = events) } },
      utils: { escape_html: (text) => text },
      msgprint: (message) => said.messages.push(message.message ?? message),
      call: async (request) => {
        said.calls.push(request)
        return { message: { ...base, ...status } }
      },
      confirm: (text, yes) => (said.confirm = { text, yes }),
    },
  })
  await refresh(frm)
  buttons.Refund()
  return said
}

const paid = (said) => {
  said.confirm.yes()
  return said.calls.at(-1).args.amount
}

test('the credit note is what the window proposes, and what leaves', async () => {
  const said = await openRefund({ came_back: 26.9, waits: null })
  assert.equal(said.dialog.values.amount, 26.9)
  assert.ok(!said.dialog.values.whole)
  assert.match(said.dialog.field('whole').label, /The whole order: CHF 75\.90/)
  said.dialog.accept()
  assert.match(said.confirm.text, /CHF 26\.90/)
  assert.equal(paid(said), 26.9)
})

test('the whole order leaves once it is ticked, and unticked the credit note comes back', async () => {
  const said = await openRefund({ came_back: 26.9, waits: null })
  said.dialog.set_value('whole', 1)
  assert.deepEqual([said.dialog.values.amount, said.dialog.field('amount').read_only], [75.9, 1])
  said.dialog.set_value('whole', 0)
  assert.deepEqual([said.dialog.values.amount, said.dialog.field('amount').read_only], [26.9, 0])
  said.dialog.set_value('whole', 1)
  said.dialog.accept()
  assert.equal(paid(said), 75.9)
})

test('more than the credit note is refused in the window', async () => {
  const said = await openRefund({ came_back: 26.9, waits: null })
  said.dialog.set_value('amount', 27)
  said.dialog.accept()
  assert.match(said.messages[0], /between 0 and CHF 26\.90/)
  assert.deepEqual([said.confirm, said.dialog.hidden], [null, false])
})

test('once the credit note is paid, nothing is proposed until the rest is ticked', async () => {
  const said = await openRefund({ came_back: 0, waits: null, refundable_amount: 49, amount_refunded: 26.9 })
  assert.equal(said.dialog.values.amount, 0)
  assert.match(said.dialog.field('whole').label, /All the rest of the order: CHF 49\.00/)
  said.dialog.accept()
  assert.equal(said.confirm, null)
  said.dialog.set_value('whole', 1)
  said.dialog.accept()
  assert.equal(paid(said), 49)
})

test('what waits for a credit note is said, never offered', async () => {
  const waits = 'Create the credit note on invoice INV-1 first.'
  const alone = await openRefund({ came_back: 0, waits, refundable_amount: 9 })
  assert.equal(alone.dialog, null)
  assert.match(alone.messages[0], /CHF 9\.00 can still be given back\. .*INV-1/)

  const said = await openRefund({ came_back: 66.9, waits })
  assert.equal(said.dialog.field('whole'), undefined)
  assert.match(said.dialog.fields.at(-1).options, /CHF 9\.00 can still be given back\. .*INV-1/)
  said.dialog.accept()
  assert.equal(paid(said), 66.9)
})

test('an order nothing came back of keeps the window it had', async () => {
  const said = await openRefund({})
  assert.equal(said.dialog.title, 'Refund Options')
  assert.equal(said.dialog.values.refund_amount, 75.9)
})
