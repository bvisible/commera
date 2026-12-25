//// Neoffice — added file (no upstream equivalent)
// The window that closes a shop sends what it shows: one shop or all of them, the words, and an hour only when one is chosen.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

const { h, nextTick, ref } = Vue
const words = (text, values) => (values ?? []).reduce((said, value, place) => said.replace(`{${place}}`, value), text)
const choice = {
  props: ['options', 'modelValue'],
  emits: ['update:modelValue'],
  render() {
    return h('div', this.options.map(({ label, value }) => h('option', { onClick: () => this.$emit('update:modelValue', value) }, label)))
  },
}
const frame = {
  props: ['actions', 'title', 'open'],
  render() {
    return h('div', [this.title, ...this.actions.map((action) => h('action', { ...action }, action.label)), this.$slots.default?.()])
  },
}
const moment = { props: ['modelValue'], emits: ['update:modelValue'], render() { return h('moment', { pick: (value) => this.$emit('update:modelValue', value) }) } }

function openWindow(closure, refusal = null) {
  const calls = []
  const CloseShopDialog = loadComponent('components/neo/CloseShopDialog', {
    DateTimePicker: moment, Dialog: frame, TabButtons: choice, Textarea: shell, dayjs: () => ({ format: () => '2026-12-24 10:00:00' }),
    bootValue: () => '', language: 'en', errorMessage: (error) => error.message, count: String, DAY_FORMAT: 'DD.MM.YYYY', __: words,
    callClosure: async (method, params) => (calls.push(params), { data: {}, error: refusal }), timeZoneName: () => '',
  })
  const open = ref(true)
  const view = mount({ render: () => h(CloseShopDialog, { closure, open: open.value, 'onUpdate:open': (value) => (open.value = value) }) })
  const find = (type, label = '') => findNode(view.root, (node) => node.type === type && node.text.includes(label))
  return { calls, find, open, press: (label) => find('option', label).props.onClick(), says: (text) => Boolean(findNode(view.root, (node) => node.text.includes(text))) }
}
const OPEN = { shop: 'Main', title: 'Main shop', closed: null, last_message: 'Back soon.', shops: [{ name: 'Main' }, { name: 'Second' }] }

test('one shop is closed unless all of them are chosen, with the words of the last time', async () => {
  const one = openWindow(OPEN)
  await one.find('action').props.onClick()
  assert.deepEqual(one.calls, [{ shop: 'Main', message: 'Back soon.', ends: null }])
  assert.equal(one.open.value, false)

  const all = openWindow(OPEN)
  all.press('The 2 shops')
  await nextTick()
  assert.ok(all.find('action', 'Close the shops'))
  await all.find('action').props.onClick()
  assert.equal(all.calls[0].shop, null)
})

test('a date is asked before a shop closes until a date, and a refusal is read in the window', async () => {
  const view = openWindow(OPEN, { message: 'Choose a time still to come.' })
  view.press('On a date')
  await nextTick()
  assert.equal(view.find('action').props.disabled, true)
  view.find('moment').props.pick('2027-01-02 08:00:00')
  await nextTick()
  assert.equal(view.find('action').props.disabled, false)
  await view.find('action').props.onClick()
  await nextTick()
  assert.equal(view.calls[0].ends, '2027-01-02 08:00:00')
  assert.equal(view.open.value, true)
  assert.ok(view.says('Choose a time still to come.'))
})

test('the words of every shop closed at once change for all of them, and which shop is not asked again', async () => {
  const view = openWindow({ ...OPEN, closed: { by: 'every_shop', message: 'We are moving.', ends: null } })
  assert.ok(!view.says('Which shop'))
  await view.find('action', 'Save').props.onClick()
  assert.deepEqual(view.calls, [{ shop: null, message: 'We are moving.', ends: null }])
})

test('a store with one shop is not asked which', () => {
  assert.ok(!openWindow({ ...OPEN, shops: [{ name: 'Main' }] }).says('Which shop'))
})

test('a time typed too early is refused in words, and does not leave', async () => {
  const view = openWindow(OPEN)
  view.press('On a date')
  await nextTick()
  view.find('moment').props.pick('2026-12-24 09:59:00')
  await nextTick()
  assert.ok(view.says('Choose a time still to come.'))
  assert.equal(view.find('action').props.disabled, true)
  view.find('moment').props.pick('2026-12-24 10:01:00')
  await nextTick()
  assert.ok(!view.says('Choose a time still to come.'))
  assert.equal(view.find('action').props.disabled, false)
})

test('the merchant reads that nothing calls a shopper back before the shop opens again', () => {
  assert.ok(openWindow(OPEN).says('The reminders of the carts and the “back in stock” alerts wait until the shop opens again.'))
})
