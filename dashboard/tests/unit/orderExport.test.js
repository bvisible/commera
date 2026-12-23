//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  actionText,
  exportParams,
  fileNameOf,
  isPeriod,
  monthSoFar,
  narrowOrders,
  onScreenText,
} from '../../src/components/order/orderExport.js'
import { loadApiModule } from '../helpers/loadApiModule.js'

const view = { tab: 'all', stage: '', search: '', sort: { key: 'date', direction: 'desc' }, filters: [] }

test('the list and its export ask the server for the same orders', () => {
  assert.deepEqual(JSON.parse(JSON.stringify(narrowOrders(view))), { sort_by: 'date', sort_order: 'desc' })
  const filters = [['grand_total', '>', 100]]
  assert.deepEqual(JSON.parse(JSON.stringify(narrowOrders({ ...view, tab: 'to_ship', stage: 'pack', search: 'Vuille', filters }))), {
    stage: 'pack',
    status: 'to_ship',
    search: 'Vuille',
    sort_by: 'date',
    sort_order: 'desc',
    conditions: '[["grand_total",">",100]]',
  })
  // A stage belongs to its tab: it does not follow the merchant to another one.
  assert.equal(narrowOrders({ ...view, tab: 'closed', stage: 'pack' }).stage, undefined)
})

test('the file of the screen is narrowed as the screen, the file of a period by its days alone', () => {
  const form = { scope: 'screen', period: { from: '2026-12-01', to: '2026-12-23' }, per: 'item', format: 'csv' }
  const narrowed = narrowOrders({ ...view, search: 'Vuille & fils' })
  assert.equal(
    exportParams(form, narrowed).toString(),
    'per=item&file_format=csv&search=Vuille+%26+fils&sort_by=date&sort_order=desc',
  )
  assert.equal(
    exportParams({ ...form, scope: 'period', per: 'order', format: 'xlsx' }, narrowed).toString(),
    'per=order&file_format=xlsx&from_date=2026-12-01&to_date=2026-12-23',
  )
})

test('the window says how many orders leave', () => {
  assert.equal(onScreenText({ label: 'All', count: 64, isNarrowed: false }), 'View “All”: 64 orders.')
  assert.equal(onScreenText({ label: 'Returns', count: 1, isNarrowed: true }), 'View “Returns”: 1 order, with your filters.')
  assert.equal(actionText(41), 'Export 41 orders')
  assert.equal(actionText(1), 'Export 1 order')
  assert.equal(actionText(0), 'Export')
  assert.equal(actionText(null), 'Export')
})

test('the period opens on the month so far, and needs its two days in order', () => {
  assert.deepEqual(monthSoFar(new Date(2026, 11, 23)), { from: '2026-12-01', to: '2026-12-23' })
  assert.deepEqual(monthSoFar(new Date(2026, 0, 1)), { from: '2026-01-01', to: '2026-01-01' })
  assert.equal(isPeriod({ from: '2026-12-01', to: '2026-12-01' }), true)
  assert.equal(isPeriod({ from: '2026-12-02', to: '2026-12-01' }), false)
  assert.equal(isPeriod({ from: '', to: '2026-12-01' }), false)
})

test('the file keeps the name the server gave it', () => {
  assert.equal(fileNameOf('attachment; filename="Orders 2026-12-23.xlsx"', 'x'), 'Orders 2026-12-23.xlsx')
  assert.equal(fileNameOf("attachment; filename=Orders.csv; filename*=UTF-8''Bestellungen%20f%C3%BCr.csv", 'x'), 'Bestellungen für.csv')
  assert.equal(fileNameOf(null, 'orders.csv'), 'orders.csv')
})

test('a refusal of the server is said in its own words, never saved as a file', async (t) => {
  const { fetchAdminFile } = await loadApiModule()
  const asked = t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ errors: [{ type: 'ValidationError', message: 'No order in this period.' }] }, { status: 417 }),
  )
  await assert.rejects(fetchAdminFile('order_export.download_orders', 'format=csv'), {
    message: 'No order in this period.',
    type: 'ValidationError',
  })
  assert.equal(asked.mock.calls[0].arguments[0], '/api/v2/method/commera.api.admin.order_export.download_orders?format=csv')
})
