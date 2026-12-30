//// Neoffice — added file (no upstream equivalent). The payment window starts on the way the buyer said they would pay.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { translateWords, UPSTREAM_WORDS } from '../../sharedWords.js'

const { startingMethod } = await import('../../src/components/order/askedPayment.js')
const FULFILMENT = readFileSync(new URL('../../src/components/order/fulfilmentView.js', import.meta.url), 'utf8')

test('a transfer the buyer announced is not booked as cash', () => {
  assert.equal(startingMethod({ payment_mode: 'Transfer Before Shipping' }), 'Bank transfer')
  assert.equal(startingMethod({ payment_mode: 'On Account' }), 'Bank transfer')
})

test('an order paid at its delivery, or that says nothing, still starts on cash', () => {
  for (const payment_mode of ['COD', '', null, undefined, 'constructor']) assert.equal(startingMethod({ payment_mode }), 'Cash')
})

test('every method the window starts on is one it offers', () => {
  const offered = FULFILMENT.match(/PAYMENT_METHODS = \[([^\]]*)\]/)[1]
  for (const payment_mode of ['Transfer Before Shipping', 'On Account', 'COD']) assert.ok(offered.includes(`'${startingMethod({ payment_mode })}'`))
})

test('the window as built asks for it each time it opens', () => {
  const end = '/dashboard/src/components/order/PaymentDialog.vue'
  const built = translateWords(readFileSync(new URL('../../src/components/order/PaymentDialog.vue', import.meta.url), 'utf8'), UPSTREAM_WORDS[end])
  assert.match(built, /import \{ startingMethod \} from '\.\/askedPayment'/)
  assert.match(built, /Object\.assign\(form, \{ amount: String\(due\.value\), method: startingMethod\(props\.order\) \}\)/)
})
