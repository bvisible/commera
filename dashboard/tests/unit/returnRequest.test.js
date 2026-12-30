//// Neoffice — added file (no upstream equivalent). What a request says to the store: a return, or an exchange until its parcel left.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  acceptText,
  actionOf,
  answerOf,
  badgeOf,
  canRefundInstead,
  deliveryLine,
  draftAnswer,
  exchangeNote,
  eyebrowOf,
  headlineOf,
  isSoldOut,
  isToSend,
  neverCameBack,
  newItemOf,
  offersOf,
  paperOf,
  receiveUrl,
  refundInsteadText,
  refuseText,
  reserveText,
  stepsOf,
  whenOf,
} from '../../src/components/order/returnRequest.js'

const year = new Date().getUTCFullYear()
const request = {
  name: 'RET-2026-00007',
  status: 'requested',
  wish: 'refund',
  paid_by: 'customer',
  label_kind: 'none',
  label_choices: ['swiss_post', 'own', 'none'],
  can_exchange: true,
  person: 'Camille Vuille',
  delivery_note: 'BL/2026-0424',
  delivered_on: `${year}-03-18 10:00:00`,
  last_return_date: `${year}-04-17`,
  lines: [{ title: 'Stoneware mug', qty: 1, reason: 'Damaged on arrival', exchange: null }],
}
const swapped = { from_label: 'Sage', to_label: 'Sage', is_same: true, stock: 6 }
const exchange = {
  ...request,
  wish: 'exchange',
  paid_by: 'shop',
  label_kind: 'swiss_post',
  exchange_leaves: 'after',
  exchange: null,
  lines: [{ ...request.lines[0], exchange: swapped }],
}
const kept = { order: 'CMD-2026-0461', is_reserved: true, is_settled: false, shipped_on: null }
const accepted = { ...exchange, status: 'accepted', answered_by: 'Alex Morand', answered_on: `${year}-03-20 09:00:00`, exchange: kept }
const back = { ...accepted, status: 'received', exchange: { ...kept, is_settled: true } }

test('a request says who asks, when the parcel came and until when the item may come back', () => {
  assert.equal(headlineOf(request), 'Camille Vuille asks for a return')
  assert.equal(headlineOf(exchange), 'Camille Vuille asks for an exchange')
  assert.equal(deliveryLine(request), 'Delivered on Mar 18. Return possible until Apr 17.')
  assert.equal(deliveryLine({ ...request, delivered_on: null, last_return_date: null }), 'This parcel is not marked as delivered yet.')
  assert.equal(deliveryLine({ delivered_on: null, last_return_date: null }), '', 'a parcel that is back was delivered')
})

test('an accepted request says who accepted it, that the goods are awaited and until when', () => {
  assert.equal(headlineOf({ ...request, status: 'accepted' }), 'Return of Camille Vuille: accepted')
  assert.equal(headlineOf(accepted), 'Exchange of Camille Vuille: accepted')
  assert.equal(deliveryLine(accepted), 'Accepted by Alex Morand on Mar 20. The goods are still to come.')
  assert.equal(
    deliveryLine({ ...accepted, send_back_by: `${year}-04-03` }),
    'Accepted by Alex Morand on Mar 20. The goods are still to come. To be sent back by Apr 3.',
  )
})

test('an exchange whose item is back says so, and whether the books are settled', () => {
  assert.equal(headlineOf(back), 'Exchange: the item is back')
  assert.equal(deliveryLine(back), 'Credit note and new invoice made, one settled by the other.')
  assert.equal(deliveryLine({ ...back, exchange: kept }), 'The credit note and the new invoice are still to be settled.')
})

test('the hour is the one of the request, then the one the item came back', () => {
  const steps = [{ key: 'back', on: `${year - 1}-02-03 11:35:00`, note: '' }]
  assert.match(whenOf({ ...back, asked_on: `${year - 1}-01-02 08:00:00`, steps }), /Feb 3/)
  assert.match(whenOf({ ...exchange, asked_on: `${year - 1}-01-02 08:00:00`, steps }), /Jan 2/)
})

test('the badge of the order says the answer still due, then the parcel to send, then the goods awaited', () => {
  assert.equal(badgeOf([]), null)
  assert.equal(badgeOf(undefined), null)
  assert.deepEqual(badgeOf([{ status: 'accepted' }, request]), { label: 'Return requested', theme: 'blue' })
  assert.deepEqual(badgeOf([{ status: 'accepted' }]), { label: 'Return accepted', theme: 'amber' })
  assert.deepEqual(badgeOf([back, exchange]), { label: 'Exchange requested', theme: 'blue' })
  assert.deepEqual(badgeOf([{ status: 'accepted' }, back]), { label: 'Exchange to send', theme: 'blue' })
  assert.deepEqual(badgeOf([accepted]), { label: 'Exchange accepted', theme: 'amber' })
  assert.deepEqual(badgeOf([{ ...accepted, exchange_leaves: 'at_once' }]), { label: 'Exchange accepted', theme: 'amber' })
  // A parcel that came back without a word is said when no request is.
  assert.deepEqual(badgeOf([], [{ delivery_note: 'DN-1' }]), { label: 'Parcel back', theme: 'orange' })
  assert.deepEqual(badgeOf([request], [{ delivery_note: 'DN-1' }]), { label: 'Return requested', theme: 'blue' })
})

test('the new item is to send once the first is back, or at once when the store chose so, and never twice', () => {
  assert.equal(isToSend(exchange), false)
  assert.equal(isToSend(accepted), false)
  assert.equal(isToSend(back), true)
  assert.equal(isToSend({ ...accepted, exchange_leaves: 'at_once' }), true)
  assert.equal(isToSend({ ...back, exchange: { ...kept, shipped_on: `${year}-04-02` } }), false)
  assert.equal(isToSend({ ...request, status: 'accepted' }), false)
})

test('an exchange is sold out when its stock no longer covers it, and never when the item is not counted', () => {
  const stocked = (stock, qty = 1) => ({ ...exchange, lines: [{ qty, exchange: { ...swapped, stock } }] })
  assert.deepEqual([stocked(0), stocked(1, 2), stocked(2, 2), stocked(null)].map(isSoldOut), [true, true, false, false])
  assert.equal(isSoldOut({ ...exchange, can_exchange: false }), true)
  assert.equal(isSoldOut({ ...stocked(0), status: 'accepted' }), false)
  assert.deepEqual(offersOf(stocked(0)), ['refund'])
})

test('an accepted exchange may still become a refund, until its new item has left or is paid', () => {
  const gone = { ...kept, shipped_on: `${year}-04-02` }
  const unsettled = { ...back, exchange: kept }
  assert.deepEqual([accepted, { ...accepted, exchange: null }, unsettled].map(canRefundInstead), [true, true, true])
  assert.deepEqual([exchange, back, { ...accepted, exchange: gone }, { ...request, status: 'accepted' }].map(canRefundInstead), [false, false, false, false])
  assert.deepEqual(offersOf(accepted), ['refund'])
  assert.equal(refundInsteadText(accepted), 'The new item goes back on sale, and the buyer is refunded once the first one is back.')
  assert.equal(refundInsteadText({ ...accepted, exchange: null }), 'The buyer is refunded once the first one is back.')
  const leftFirst = { ...unsettled, exchange: { ...unsettled.exchange, ...gone, is_settled: false, order: 'SO-9' } }
  assert.equal(canRefundInstead(leftFirst), true)
  assert.equal(refundInsteadText(leftFirst), 'The new item has left and its buyer now owes it: write its invoice from order SO-9.')
  assert.equal(refundInsteadText(unsettled), 'The new item goes back on sale. The first one is back: the buyer is still to be refunded.')
})

test('an exchange whose new item has left is only closed when the first one never came back', () => {
  const left = { ...accepted, exchange: { ...kept, shipped_on: `${year}-04-02` } }
  assert.equal(neverCameBack(left), true)
  assert.deepEqual([accepted, { ...left, status: 'received' }, exchange, { ...request, status: 'accepted' }].map(neverCameBack), [false, false, false, false])
  assert.deepEqual([actionOf(left, 'exchange', true), actionOf(accepted, 'exchange', true)], ['Close the exchange', 'Refuse the exchange'])
  assert.deepEqual([actionOf(accepted, 'refund', false), actionOf(exchange, 'refund', false)], ['Refund instead', 'Accept the return'])
})

test('the line of an exchange says why and how many are left, then the order that replaces it', () => {
  assert.equal(newItemOf(exchange.lines[0]), 'The same one, new')
  assert.equal(newItemOf({ exchange: { ...swapped, is_same: false, to_label: 'L' } }), 'L')
  assert.equal(exchangeNote(exchange, exchange.lines[0]), 'Reason: Damaged on arrival · 6 in stock')
  assert.equal(exchangeNote(exchange, { qty: 2, reason: '', exchange: { ...swapped, stock: 0 } }), '× 2 · Sold out')
  assert.equal(exchangeNote(exchange, { qty: 1, reason: '', exchange: { ...swapped, stock: null } }), '')
  assert.equal(exchangeNote(accepted, exchange.lines[0]), 'Reason: Damaged on arrival')
  assert.equal(exchangeNote(back, exchange.lines[0]), 'Order CMD-2026-0461, nothing to pay · reserved')
})

test('the store reads which paper leaves and who pays, and what a missing label costs it', () => {
  assert.deepEqual(paperOf(exchange), { text: 'Camille Vuille receives the Swiss Post label.', payer: 'Return paid by you.' })
  assert.match(paperOf({ ...exchange, label_kind: 'own' }).text, /receives your label/)
  assert.match(paperOf({ ...exchange, label_kind: 'none' }).text, /pays the postage and keeps the receipt: pay it back with the item/)
  assert.match(paperOf({ ...exchange, paid_by: 'customer' }).text, /a Swiss Post label to pay at the counter/)
  assert.match(paperOf({ ...exchange, paid_by: 'customer', label_kind: 'none' }).text, /the address and a slip/)
  assert.equal(paperOf(request).payer, 'Return paid by the customer.')
})

test('nothing is said to be reserved before it is', () => {
  assert.equal(reserveText(request), '')
  assert.match(reserveText(exchange), /^The new item is reserved as soon as you accept\./)
  assert.match(reserveText({ ...exchange, can_exchange: false }), /sold out/)
  assert.match(reserveText({ ...accepted, exchange: null }), /was cancelled/)
  assert.match(reserveText(accepted), /^The new item is reserved\. It leaves once the first one is back\.$/)
  assert.match(reserveText({ ...accepted, exchange_leaves: 'at_once' }), /It can leave now\.$/)
  assert.match(reserveText({ ...accepted, exchange: { ...kept, is_reserved: false } }), /is not reserved/)
  assert.match(reserveText({ ...accepted, exchange: { ...kept, shipped_on: `${year}-04-02` } }), /left on Apr 2\.$/)
})

test('the four steps are named, and one says its note rather than its day', () => {
  const steps = stepsOf({
    steps: [
      { key: 'asked', on: `${year}-03-19 18:20:00`, note: '' },
      { key: 'accepted', on: `${year}-03-20 09:00:00`, note: '' },
      { key: 'back', on: `${year}-03-25 11:35:00`, note: 'set aside, damaged' },
      { key: 'sent', on: null, note: '' },
    ],
  })
  assert.deepEqual(steps.map((step) => step.label), ['Requested', 'Accepted', 'Back', 'Sent'])
  assert.deepEqual(steps.map((step) => step.note), ['Mar 19', 'Mar 20', 'set aside, damaged', ''])
  assert.deepEqual(steps.map((step) => step.isDone), [true, true, true, false])
})

test('the answer starts from what the buyer asked, within what the store can do', () => {
  assert.deepEqual(offersOf(exchange), ['exchange', 'refund'])
  assert.deepEqual(offersOf({ ...exchange, can_exchange: false }), ['refund'])
  assert.deepEqual(draftAnswer(exchange), { wish: 'exchange', paid_by: 'shop', label_kind: 'swiss_post', word: '' })
  assert.equal(draftAnswer({ ...exchange, can_exchange: false }).wish, 'refund')
  // The buyer pays: the first label the store can use waits for the shop to pay instead.
  assert.equal(draftAnswer(request).label_kind, 'swiss_post')
  assert.equal(draftAnswer({ ...exchange, label_choices: ['own', 'none'] }).label_kind, 'own')
})

test('what was chosen stays while the request is read again, except what is no longer possible', () => {
  const chosen = { wish: 'exchange', paid_by: 'shop', label_kind: 'own', word: 'Sorry about this.' }
  assert.deepEqual(draftAnswer(exchange, chosen), chosen)
  assert.deepEqual(draftAnswer({ ...exchange, can_exchange: false, label_choices: ['none'] }, chosen), {
    ...chosen,
    wish: 'refund',
    label_kind: 'none',
  })
})

test('an answer names a label only when the shop pays: a customer who pays gets the one of the settings', () => {
  const chosen = { wish: 'exchange', paid_by: 'shop', label_kind: 'own', word: '  Sorry about this.  ' }
  assert.deepEqual(answerOf(chosen), { accepted: 1, wish: 'exchange', paid_by: 'shop', label_kind: 'own', word: 'Sorry about this.' })
  assert.deepEqual(answerOf({ ...chosen, paid_by: 'customer' }), { accepted: 1, wish: 'exchange', paid_by: 'customer', word: 'Sorry about this.' })
})

test('the window names the buyer, the item and what its button does', () => {
  assert.equal(eyebrowOf(request), 'Camille Vuille · Stoneware mug')
  assert.equal(eyebrowOf({ ...request, lines: [...request.lines, { title: 'Apron' }] }), 'Camille Vuille · 2 items')
  assert.deepEqual([acceptText('exchange'), acceptText('refund')], ['Accept the exchange', 'Accept the return'])
  assert.deepEqual([refuseText('exchange'), refuseText('refund')], ['Refuse the exchange', 'Refuse the return'])
})

test('the returns window of the ERP opens on the parcel and knows the way back', () => {
  const url = new URL(receiveUrl(request, '/commera/orders/CMD-2026-0424'), 'https://shop.test')
  assert.equal(url.pathname, '/app/delivery-note/BL%2F2026-0424')
  assert.equal(url.searchParams.get('customer_return'), 'RET-2026-00007')
  assert.equal(url.searchParams.get('back'), '/commera/orders/CMD-2026-0424')
})
