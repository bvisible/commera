//// Neoffice — added file (no upstream equivalent). Settings → Returns: what is saved, what waits, and what the server refuses.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as Vue from 'vue'
import * as helpers from '../../src/components/settings/returnSettings.js'
import { errorMessage } from '../../src/data/errors.js'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'
import { settingsSource } from '../helpers/settingsSource.js'

const { addReason, changeReason, isPdf, removeReason, saveAnswerFor } = helpers
const { h, nextTick, reactive } = Vue
const settle = async () => {
  for (let turn = 0; turn < 6; turn += 1) await nextTick()
}
const source = (path) => readFileSync(new URL(`../../src/${path}`, import.meta.url), 'utf8')

const reason = (label, offers = 'both', payer = 'customer') => ({ name: label, label, offers, paid_by: payer })

test('a reason is added once, without its spare spaces, and costs the shop nothing until it says so', () => {
  const size = reason('Wrong size')
  assert.deepEqual(addReason([size], '  Too   heavy '), [size, { label: 'Too heavy', offers: 'both', paid_by: 'customer' }])
  assert.equal(addReason([size], 'wrong SIZE'), null)
  assert.equal(addReason([size], '   '), null)
})

test('a change touches its own reason alone, and so does a removal', () => {
  const list = [reason('Wrong size'), reason('Damaged on arrival')]
  assert.deepEqual(changeReason(list, 1, { paid_by: 'shop' }), [list[0], { ...list[1], paid_by: 'shop' }])
  assert.deepEqual(removeReason(list, 0), [list[1]])
  assert.equal(list.length, 2)
})

test('the label of the shop is a PDF, whatever the browser says of its type', () => {
  assert.equal(isPdf({ name: 'label.pdf', type: '' }), true)
  assert.equal(isPdf({ name: 'label', type: 'application/pdf' }), true)
  assert.equal(isPdf({ name: 'label.png', type: 'image/png' }), false)
})

test('the page says what a save changed', () => {
  assert.equal(saveAnswerFor({ accepts: 1, days: 30 }), 'Your customers can ask for a return')
  assert.equal(saveAnswerFor({ accepts: 0 }), 'Online returns are off')
  assert.equal(saveAnswerFor({ days: 30 }), 'Time to return saved')
  assert.equal(saveAnswerFor({ reasons: '[]' }), 'Reasons saved')
  assert.equal(saveAnswerFor({ label_kind: 'none' }), 'Return label saved')
  assert.equal(saveAnswerFor({ in_store: 1 }), 'Saved')
})

test('the returns have their own line under the pickup locations, and leave the checkout', () => {
  const tabs = [...settingsSource.matchAll(/\bvalue:\s*'([^']+)'/g)].map((match) => match[1])
  assert.equal(tabs[tabs.indexOf('pickup') + 1], 'returns')
  assert.match(settingsSource, /value: 'returns',\s+group: 'selling',\s+label: __\('Returns'\),\s+icon: 'lucide-rotate-ccw'/)
  assert.doesNotMatch(source('components/settings/CheckoutSettings.vue'), /<\w*Return\w*Settings|return items/)
})

// ---- The page itself ----

const SAVED = {
  accepts: true,
  days: 30,
  reasons: [reason('Damaged on arrival', 'both', 'shop'), reason('Wrong size')],
  label: { kind: 'none', file: null, swiss_post_linked: true, swiss_post_offered: true },
  exchange_leaves: 'after',
  in_store: { on: true, address: '1 Model Street, 1000 Sampletown' },
}
const select = {
  props: ['modelValue', 'options', 'disabled'],
  emits: ['update:modelValue'],
  render() {
    return h('select', { ...this.$attrs, value: this.modelValue, pick: (value) => this.$emit('update:modelValue', value) })
  },
}
const field = {
  props: ['modelValue'],
  emits: ['update:modelValue'],
  methods: { focus() {} },
  render() {
    return h('field', { ...this.$attrs, value: this.modelValue, type: (value) => this.$emit('update:modelValue', value) })
  },
}
const box = {
  props: ['title', 'description'],
  render() {
    return h('div', [this.title, this.$slots.description?.() ?? this.description, this.$slots.default?.()])
  },
}

async function openPage(saved = SAVED, refusal = null) {
  const calls = []
  const settings = { tab: 'returns' }
  const read = reactive({ data: saved, error: null, reload: () => {} })
  const save = reactive({ data: null, error: null, loading: false })
  const ReturnSettings = loadComponent('components/settings/ReturnSettings', {
    ...helpers, Button: shell, EmptyState: box, Select: select, SettingsBody: box, SettingsPanelHeader: box, SettingsRow: box, SettingsSkeleton: box,
    Switch: select, TextInput: field, errorMessage, settings, toast: { success: (text) => calls.push(text) },
    __: (text, values = []) => text.replace(/\{(\d)\}/g, (_, place) => values?.[place]),
    trySubmit: async (_action, patch) => {
      calls.push(patch)
      Object.assign(save, refusal ? { error: new Error(refusal) } : { data: { ...saved, ...patch, reasons: saved.reasons, label: saved.label, in_store: saved.in_store } })
      return !refusal
    },
    useAdminAction: () => save, useAdminRead: () => read,
    useFileUpload: () => ({ upload: async (file, options) => (calls.push(options), { name: 'FILE-7', file_name: file.name }) }),
  })
  const { root } = mount({ render: () => h(ReturnSettings, { active: true }) })
  await settle()
  const words = (node) => [node.text, node.props?.label, ...node.children.map(words)].filter(Boolean).join(' ')
  const find = (type, match = () => true) => findNode(root, (node) => node.type === type && match(node))
  return { calls, find, settings, says: (text) => words(root).includes(text), labelled: (type, text) => find(type, (node) => node.props['aria-label']?.includes(text)) }
}
const radio = (page, value) => page.find('input', (node) => node.props.type === 'radio' && node.props.value === value)

test('each reason says what it opens and who pays, and one change sends the whole list', async () => {
  const page = await openPage()
  // On a phone the head of the table is gone: the line itself says whose choice « The customer » is.
  assert.ok(page.find('span', (node) => node.props.class === 'neo-reasons__said'))
  page.labelled('select', 'Return paid by · Wrong size').props.pick('shop')
  await settle()
  assert.deepEqual(JSON.parse(page.calls[0].reasons), [SAVED.reasons[0], { ...SAVED.reasons[1], paid_by: 'shop' }])
  assert.equal(page.calls[1], 'Reasons saved')
})

test('a refused value is said under its field, and stays said until the next save', async () => {
  const page = await openPage(SAVED, 'ValidationError: Choose between 1 and 3650 days.')
  const target = { value: '0' }
  page.labelled('field', 'Time to return').props.onChange({ target })
  await settle()
  assert.ok(page.says('Choose between 1 and 3650 days.'))
  assert.equal(target.value, 30)
  assert.deepEqual(page.calls, [{ days: 0 }])
})

test('the switch waits for the delay, then both leave together', async () => {
  const page = await openPage({ ...SAVED, accepts: false, days: 0 })
  assert.ok(!page.says('Reasons offered'))
  page.find('select').props.pick(true)
  await settle()
  assert.deepEqual(page.calls, [])
  assert.ok(page.says('The button appears once this is saved.'))
  page.labelled('field', 'Time to return').props.onChange({ target: { value: '14' } })
  await settle()
  assert.deepEqual(page.calls[0], { accepts: 1, days: 14 })
})

test('Swiss Post is chosen once the parcel account is linked: until then the page leads to it', async () => {
  const linked = await openPage()
  assert.ok(linked.says('Linked with your parcel account'))
  assert.equal(radio(linked, 'swiss_post').props.disabled, false)

  const page = await openPage({ ...SAVED, label: { ...SAVED.label, swiss_post_linked: false } })
  assert.equal(radio(page, 'swiss_post').props.disabled, true)
  page.find('button', (node) => node.children.some((child) => child.text?.includes('Swiss Post account')) || node.text.includes('Swiss Post account')).props.onClick({ preventDefault() {} })
  assert.equal(page.settings.tab, 'shipping')

  const without = await openPage({ ...SAVED, label: { ...SAVED.label, swiss_post_offered: false } })
  assert.equal(radio(without, 'swiss_post'), undefined)
})

test('the label of the shop is sent privately, by its file alone, and shows its name once there', async () => {
  const page = await openPage()
  const chosen = page.find('input', (node) => node.props.type === 'file')
  await chosen.props.onChange({ target: { files: [{ name: 'return.png', type: 'image/png' }], value: 'x' } })
  await settle()
  assert.ok(page.says('This file is not a PDF.'))
  assert.deepEqual(page.calls, [])

  await chosen.props.onChange({ target: { files: [{ name: 'return.pdf', type: 'application/pdf' }], value: 'x' } })
  assert.deepEqual(page.calls, [{ private: true }, { label_kind: 'own', label_file: { name: 'FILE-7' } }, 'Return label saved'])

  const kept = await openPage({ ...SAVED, label: { ...SAVED.label, kind: 'own', file: { name: 'return.pdf', url: '/private/files/return.pdf' } } })
  assert.ok(kept.says('return.pdf'))
})

test('a shop without an address cannot take items back, and learns where to write it', async () => {
  const page = await openPage({ ...SAVED, in_store: { on: true, address: null } })
  const bring = page.labelled('select', 'Bring back to the shop')
  assert.equal(bring.props.value, false)
  assert.ok(page.says('once the shop has an address'))
  page.find('button', (node) => node.text.includes('Settings → General')).props.onClick()
  assert.equal(page.settings.tab, 'general')
})
