//// Neoffice — added file (no upstream equivalent). The papers slipped into a parcel, and the parcel that comes back by its label.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as Vue from 'vue'
import * as helpers from '../../src/components/order/parcelPapers.js'
import { deliveryLine } from '../../src/components/order/returnRequest.js'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

const { foundOrderRoute, labelText, papersOf, papersUrl, readParcelNumber, receivedAlready } = helpers
const { h, nextTick, reactive, ref } = Vue
const settle = async () => {
  for (let turn = 0; turn < 8; turn += 1) await nextTick()
}
const fill = (text, values = []) => text.replace(/\{(\d)\}/g, (_, place) => values?.[place])
const words = (node) => [node.text, node.props?.label, ...node.children.map(words)].filter(Boolean).join(' ')
const source = (path) => readFileSync(new URL(`../../src/${path}`, import.meta.url), 'utf8')

test('a label looked up once its parcel is in says so, and opens the way in for what was left in the box', () => {
  const calls = []
  const again = () => calls.push('again')
  assert.equal(receivedAlready({ delivery_note: null, is_received: false, is_left: false }, again), null, 'its card is on the page')
  assert.equal(receivedAlready(undefined, again), null)
  const [whole, plain] = receivedAlready({ is_received: true, is_left: false }, again)
  assert.deepEqual([whole, plain.action], ['This parcel has already been received.', undefined])
  const [, { action }] = receivedAlready({ is_received: true, is_left: true }, again)
  assert.equal(action.label, 'Receive the rest')
  action.onClick()
  assert.deepEqual(calls, ['again'])
})

test('the menu counts the pages it is sure of: a long packing slip may take two', () => {
  assert.deepEqual(papersOf(2).map(({ label, pages }) => [label, pages]), [
    ['Packing slip and return sheet', '2 pages'],
    ['Packing slip alone', '1 page'],
    ['Return sheet alone', '1 page'],
  ])
  assert.deepEqual(papersOf(9).map(({ pages }) => pages), ['', '', '1 page'])
})

test('the papers of several parcels are one address', () => {
  const url = new URL(papersUrl(['DN 1', 'DN-2'], 'slip'), 'https://shop.test')
  assert.deepEqual(JSON.parse(url.searchParams.get('delivery_notes')), ['DN 1', 'DN-2'])
  assert.equal(url.searchParams.get('papers'), 'slip')
})

test('a parcel is read from its eighteen digits, with or without their dots, and from nothing else', () => {
  assert.equal(readParcelNumber('99.01.000567.00000199'), '990100056700000199')
  assert.equal(readParcelNumber(' 990100056700000199 '), '990100056700000199')
  for (const typed of [undefined, null, '', 'CMD-2026-0424', '99.01', ['990100056700000199', '1']]) assert.equal(readParcelNumber(typed), '')
  assert.equal(foundOrderRoute('SO-1', 'nadia'), '/orders/SO-1')
})

test('the line of a parcel says who pays its return', () => {
  assert.equal(labelText({ paid_by: 'shop' }), 'Return label paid by you')
  assert.equal(labelText({ paid_by: 'customer' }), 'Return label paid by the customer')
})

test('the head of a parcel offers the three papers of a shop that slips a sheet, and nothing else', async () => {
  const printed = []
  const dropdown = {
    props: ['options'],
    render() {
      return h('div', this.options.map((option) => h('option', { onClick: option.onClick }, option.label)))
    },
  }
  const open = (isOn) => {
    const papers = { isOn: () => isOn, isBusy: () => false, print: (...asked) => printed.push(asked) }
    const Print = loadComponent('components/order/PackagePrint', { ...helpers, Button: shell, Dropdown: dropdown, __: fill, useParcelPapers: () => papers })
    return mount({ render: () => h(Print, { pkg: { id: 'DN-1', lines: [{}] } }) }).root
  }
  assert.equal(words(open(false)), '')
  findNode(open(true), (node) => node.type === 'option' && words(node) === 'Return sheet alone').props.onClick()
  assert.deepEqual(printed, [['DN-1', 'sheet']])
})

// ---- The page of an order ----

function openOrder({ refusals = [], query = {}, isBlocked = false, isRefused = false, noted = [] } = {}) {
  const calls = []
  const tab = { closed: false, opener: 'page', location: { replace: (url) => calls.push(['shows', url.split('?')[1]]) }, close: () => (tab.closed = true) }
  const route = reactive({ params: { id: 'SO-1' }, query })
  const provided = {}
  const answers = { 'return_sheets.prepare_sheets': { refusals }, 'return_sheets.note_parcel_back': { delivery_note: 'DN-1' }, 'return_sheets.forget_parcel_back': null }
  const names = ['inject', 'provide', 'watch', 'toast', 'trySubmit', 'useAdminAction', '__', 'orderRoute', 'papersUrl', 'readParcelNumber', 'receivedAlready', 'window']
  const text = source('components/order/returnSheet.js').replace(/^import .*\n/gm, '').replace(/^export /gm, '')
  const { usePapersPrinter, useReturnSheet } = new Function(...names, `${text}\nreturn { usePapersPrinter, useReturnSheet }`)(
    () => null,
    (key, value) => Object.assign(provided, value),
    Vue.watch,
    { success: (said, options) => calls.push(['says', said, options.action.onClick]), info: (said, options) => calls.push(['tells', said, options.action?.onClick]), warning: (said) => calls.push(['warns', said]), error: (said) => calls.push(['refuses', said]) },
    async (action, params) => {
      calls.push([action.path.split('.')[1], params])
      return !isRefused
    },
    (path) => ({ path, get data() { return (path.endsWith('note_parcel_back') && noted.shift()) || answers[path] }, loading: false }),
    fill,
    (name) => `/orders/${name}`,
    papersUrl,
    readParcelNumber,
    receivedAlready,
    { open: () => (isBlocked ? null : tab), location: { assign: (url) => calls.push(['goes', url.split('?')[0]]) } },
  )
  const order = ref({ return_sheet: true, return_labels: { 'DN-1': { number: '99.01', paid_by: 'customer' } } })
  const reload = async () => calls.push(['reload'])
  useReturnSheet({ order, route, router: { replace: (path) => calls.push(['address', path]) }, reload })
  return { calls, order, papers: provided, printMany: usePapersPrinter().print, route, tab }
}

test('the tab opens with the click, the label is asked for, then the papers are shown there', async () => {
  const { calls, papers, tab } = openOrder()
  await papers.print('DN-1', 'both')
  assert.equal(tab.opener, null)
  assert.deepEqual(calls.map(([what]) => what), ['prepare_sheets', 'shows', 'reload'])
  assert.deepEqual(calls[0][1], { delivery_notes: '["DN-1"]' })
})

test('a packing slip alone asks for no label', async () => {
  const { calls, papers } = openOrder()
  await papers.print('DN-1', 'slip')
  assert.deepEqual(calls.map(([what]) => what), ['shows'])
})

test('a label refused is said and the papers still print; a refused print closes its tab', async () => {
  const warned = openOrder({ refusals: ['Swiss Post does not answer.'] })
  await warned.papers.print('DN-1', 'both')
  assert.deepEqual(warned.calls.map(([what]) => what), ['prepare_sheets', 'warns', 'shows', 'reload'])
  assert.match(warned.calls[1][1], /your address instead\. Swiss Post does not answer\.$/)

  const refused = openOrder({ isRefused: true })
  await refused.papers.print('DN-1', 'both')
  assert.equal(refused.tab.closed, true)
  assert.ok(!refused.calls.some(([what]) => what === 'shows'))
})

test('many parcels ask for their labels a few at a time, and print together', async () => {
  const { calls, printMany } = openOrder({ refusals: ['No.'] })
  const parcels = Array.from({ length: 23 }, (_, index) => `DN-${index}`)
  await printMany(parcels)
  const asked = calls.filter(([what]) => what === 'prepare_sheets').map(([, params]) => JSON.parse(params.delivery_notes))
  assert.deepEqual(asked.map((some) => some.length), [3, 3, 3, 3, 3, 3, 3, 2])
  assert.deepEqual(asked.flat(), parcels)
  assert.deepEqual(calls.slice(8).map(([what]) => what), ['warns', 'shows'])
})

test('more parcels than one print takes are refused before any label is made', async () => {
  const { calls, printMany } = openOrder()
  await printMany(Array.from({ length: 101 }, (_, index) => `DN-${index}`))
  assert.deepEqual(calls.map(([what]) => what), ['refuses'])
})

test('a browser that blocks the tab shows the papers in the page', async () => {
  const { calls, papers } = openOrder({ isBlocked: true })
  await papers.print('DN-1', 'slip')
  assert.deepEqual(calls, [['goes', '/api/method/commera.api.admin.return_sheets.print_papers']])
})

test('an order opened by its label writes the parcel once, forgets the number, and can be undone', async () => {
  const { calls, route } = openOrder({ query: { parcel: '990100056700000199' } })
  await settle()
  assert.deepEqual(calls.map(([what]) => what), ['address', 'note_parcel_back', 'says', 'reload'])
  assert.deepEqual(calls[1][1], { sales_order: 'SO-1', number: '990100056700000199', again: 0 })
  await calls[2][2]()
  assert.deepEqual(calls.slice(4), [['forget_parcel_back', { sales_order: 'SO-1', delivery_note: 'DN-1' }], ['reload']])

  route.query = {}
  await settle()
  assert.equal(calls.length, 6)
  const other = openOrder({ query: { parcel: 'nadia' } })
  await settle()
  assert.deepEqual(other.calls, [['address', '/orders/SO-1']])
})

test('a parcel received already is said, and the rest of it is let in on the word of the merchant alone', async () => {
  const { calls } = openOrder({ query: { parcel: '990100056700000199' }, noted: [{ delivery_note: null, is_received: true, is_left: true }] })
  await settle()
  assert.deepEqual(calls.map(([what]) => what), ['address', 'note_parcel_back', 'tells'])
  await calls[2][2]()
  assert.deepEqual(calls.slice(3).map(([what]) => what), ['note_parcel_back', 'says', 'reload'])
  assert.equal(calls[3][1].again, 1)
})

test('the card of a parcel says its label, that nothing was asked, and until when it can be sent back', () => {
  const year = new Date().getUTCFullYear()
  const heard = []
  const parcel = {
    delivery_note: 'DN-1', number: '99.01.000567.00000199', first_name: 'Nadia', printed_on: `${year}-03-16 10:00:00`,
    back_on: `${year}-03-28 11:35:00`, delivered_on: `${year}-03-18 10:00:00`, last_return_date: `${year}-04-17`,
  }
  const show = (canWrite, canReceive = true) => {
    const Card = loadComponent('components/order/ReturnedParcelCard', { Button: shell, __: fill, deliveryLine, receivedText: () => 'today', shortDate: (day) => String(day).slice(0, 10) })
    const on = Object.fromEntries(['onReceive', 'onWrite', 'onForget'].map((name) => [name, () => heard.push(name)]))
    return mount({ render: () => h(Card, { parcel, person: 'Nadia Vuille', canWrite, canReceive, ...on }) }).root
  }
  const card = show(true)
  for (const said of ['A parcel of this order came back', '99.01.000567.00000199', 'with delivery note DN-1.', 'Nadia Vuille asked for nothing online', 'Write to Nadia']) {
    assert.ok(words(card).includes(said), said)
  }
  for (const label of ['It is not back', 'Write to Nadia', 'Receive the return']) findNode(card, (node) => node.type === 'button' && words(node).includes(label)).props.onClick()
  assert.deepEqual(heard, ['onForget', 'onWrite', 'onReceive'])
  assert.ok(!words(show(false)).includes('Write to'))
  assert.ok(!words(show(true, false)).includes('Receive the return'), 'nobody is sent to a window that has nothing to receive')
  assert.ok(words(show(true, false)).includes('Open in the ERP'))
  assert.ok(!words(show(true)).includes('Open in the ERP'))
})
