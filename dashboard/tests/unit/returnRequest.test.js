//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { badgeOf, deliveryLine, headlineOf, receiveUrl } from '../../src/components/order/returnRequest.js'
import { addReason, saveAnswerFor } from '../../src/components/settings/returnSettings.js'

const year = new Date().getUTCFullYear()
const request = {
  name: 'RET-2026-00007',
  status: 'requested',
  person: 'Camille Vuille',
  delivery_note: 'BL/2026-0424',
  delivered_on: `${year}-03-18 10:00:00`,
  last_return_date: `${year}-04-17`,
}

test('a request says who asks, when the parcel came and until when the item may come back', () => {
  assert.equal(headlineOf(request), 'Camille Vuille asks for a return')
  assert.equal(deliveryLine(request), 'Delivered on Mar 18. Return possible until Apr 17.')
  assert.equal(deliveryLine({ ...request, delivered_on: null, last_return_date: null }), '')
})

test('an accepted request says who accepted it and that the goods are awaited', () => {
  const accepted = { ...request, status: 'accepted', answered_by: 'Alex Morand', answered_on: `${year}-03-20 09:00:00` }
  assert.equal(headlineOf(accepted), 'Return of Camille Vuille: accepted')
  assert.equal(deliveryLine(accepted), 'Accepted by Alex Morand on Mar 20. The goods are still to come.')
})

test('the badge of the order says the answer that is still due before the goods that are', () => {
  assert.equal(badgeOf([]), null)
  assert.equal(badgeOf(undefined), null)
  assert.deepEqual(badgeOf([{ status: 'accepted' }, request]), { label: 'Return requested', theme: 'blue' })
  assert.deepEqual(badgeOf([{ status: 'accepted' }]), { label: 'Return accepted', theme: 'amber' })
})

test('the returns window of the ERP opens on the parcel and knows the way back', () => {
  const url = new URL(receiveUrl(request, '/commera/orders/CMD-2026-0424'), 'https://shop.test')
  assert.equal(url.pathname, '/app/delivery-note/BL%2F2026-0424')
  assert.equal(url.searchParams.get('customer_return'), 'RET-2026-00007')
  assert.equal(url.searchParams.get('back'), '/commera/orders/CMD-2026-0424')
})

test('a reason is added once, without its spare spaces', () => {
  assert.deepEqual(addReason(['Wrong size'], '  Too   heavy '), ['Wrong size', 'Too heavy'])
  assert.equal(addReason(['Wrong size'], 'wrong SIZE'), null)
  assert.equal(addReason(['Wrong size'], '   '), null)
})

test('the saved switch says what it changes for the buyer', () => {
  assert.equal(saveAnswerFor({ accepts: 1, days: 30 }), 'Your customers can ask for a return')
  assert.equal(saveAnswerFor({ accepts: 0 }), 'Online returns are off')
  assert.equal(saveAnswerFor({ days: 30 }), 'Time to return saved')
  assert.equal(saveAnswerFor({ reasons: '[]' }), 'Reasons saved')
})
