//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import test from 'node:test'
import { addedBody, addedTitle, itemsLeftLabel, putOnlineLabel, soleProduct, stateOf, takeLabel } from '../../src/data/addedProducts.js'

const ready = { is_online: false, is_ready: true, needs_price: false }
const unpriced = { is_online: false, is_ready: false, needs_price: true }
const online = { is_online: true, is_ready: false, needs_price: false }

test('one item taken without a remark opens its page', () => {
  assert.equal(soleProduct({ created: 1, failed: [], folded: [] }, ['CAR-075']), 'CAR-075')
})

test('several items, a refusal or a folded option go to the summary', () => {
  assert.equal(soleProduct({ created: 2, failed: [], folded: [] }, ['A', 'B']), null)
  assert.equal(soleProduct({ created: 1, failed: [{ item_code: 'B' }], folded: [] }, ['A', 'B']), null)
  assert.equal(soleProduct({ created: 1, failed: [], folded: [] }, ['A', 'B']), null)
  assert.equal(soleProduct({ created: 1, failed: [], folded: [{ item_code: 'A' }] }, ['A']), null)
  assert.equal(soleProduct({ created: 0, failed: [], folded: [] }, ['A']), null)
  assert.equal(soleProduct(null, ['A']), null)
})

test('the summary counts what is ready and what waits for a price', () => {
  assert.equal(addedBody([ready, ready, unpriced]), '2 are ready. 1 needs a price.')
  assert.equal(addedBody([ready]), '1 is ready.')
  assert.equal(addedBody([unpriced, unpriced]), '2 need a price.')
  assert.equal(addedBody([online]), '')
})

test('the state of a product says what it lacks first', () => {
  assert.deepEqual(stateOf(online), { label: 'Online', tone: 'success' })
  assert.deepEqual(stateOf(ready), { label: 'Ready', tone: 'success' })
  assert.deepEqual(stateOf(unpriced), { label: 'No price', tone: 'warn' })
  assert.deepEqual(stateOf({ is_online: false, is_ready: false, needs_price: false }), { label: 'To complete', tone: 'warn' })
})

test('the labels agree with their count', () => {
  assert.equal(takeLabel(0), 'Add to the shop')
  assert.equal(takeLabel(1), 'Add 1 product')
  assert.equal(takeLabel(3), 'Add 3 products')
  assert.equal(itemsLeftLabel(1), '1 item not in the shop yet')
  assert.equal(putOnlineLabel(2), 'Put online the 2 that are ready')
  assert.equal(addedTitle(3, null), '3 products added, not online yet')
  assert.equal(addedTitle(3, 2), '2 products are online')
  assert.equal(addedTitle(3, 0), 'No product went online')
})
