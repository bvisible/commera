//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { contentsOf, reminderText, whyNoReminder } from '../../src/components/neo/cartText.js'

test('a cart names its first articles and counts the others', () => {
  const items = [{ title: 'Glass', qty: 12 }, { title: 'Carafe', qty: 1 }]
  assert.equal(contentsOf({ items, more: 0 }), '12 × Glass, Carafe')
  assert.equal(contentsOf({ items, more: 1 }), '12 × Glass, Carafe and 1 more')
  assert.equal(contentsOf({ items, more: 3 }), '12 × Glass, Carafe and 3 more')
})

test('a reminder that left says when, one there is nobody to send to says nothing', () => {
  assert.match(reminderText({ state: 'Sent', sent_on: '2026-12-02 10:00:00', checkout: 'C1' }), /^Sent on /)
  assert.equal(reminderText({ state: 'Failed', checkout: 'C1' }), 'Not sent')
  assert.equal(reminderText({ state: null, checkout: null }), '')
})

test('a reminder that cannot leave says why', () => {
  const why = (values) => whyNoReminder({ state: 'Not Sent', checkout: 'C1', can_send: false, shop_closed: false, ...values })
  assert.equal(why({ can_send: true }), '')
  assert.match(why({ checkout: null }), /never reached the checkout/)
  assert.match(why({ state: 'Sent', shop_closed: true }), /reminded already/)
  assert.match(why({ shop_closed: true }), /shop is closed/)
  assert.match(why({}), /still at the checkout/)
})
