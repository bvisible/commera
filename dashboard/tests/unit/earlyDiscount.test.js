//// Neoffice — added file (no upstream equivalent). « 2 % at 10 days »: the two amounts a payment window offers.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { translateWords, UPSTREAM_WORDS } from '../../sharedWords.js'

globalThis.window ??= {}
window.commera = { boot: { language: 'en', number_format: "#'###.##", currency: 'CHF' } }

const { amountChoices, collectionHint, leftAfter } = await import('../../src/components/order/earlyDiscount.js')

const order = {
  amount_due: 300,
  early_discount: { amount: 294, discount: 6, percent: 2, until: '2020-01-04' },
}
const money = (amount) => amount.toFixed(2)

test('an amount is offered in one click with the discount and without it, the whole one first', () => {
  const [whole, less] = amountChoices(order)
  assert.deepEqual([whole.amount, whole.until], [300, ''])
  assert.equal(less.amount, 294)
  assert.match(less.name, /2%/)
  assert.match(less.until, /4/)
})

test('a discount written as an amount names no percentage', () => {
  const [, less] = amountChoices({ ...order, early_discount: { ...order.early_discount, percent: null } })
  assert.doesNotMatch(less.name, /%/)
})

test('without a discount that runs, the window stays as it was', () => {
  assert.deepEqual(amountChoices({ amount_due: 300, early_discount: null }), [])
  assert.equal(leftAfter({ amount_due: 300, early_discount: null }, 294), 6)
})

test('the exact amount less the discount leaves nothing; any other amount is a part of the price', () => {
  assert.equal(leftAfter(order, 294), 0)
  assert.equal(leftAfter(order, 300), 0)
  assert.equal(leftAfter(order, 293), 7)
  assert.equal(leftAfter(order, 297), 3)
  assert.equal(leftAfter(order, 294, 296), 2, 'an offer made on 300 is worth nothing once 296 are due')
  assert.match(collectionHint(order, '294.00', money), /294\.00.*6\.00/)
  assert.doesNotMatch(collectionHint(order, '294.00', money), /left/)
  assert.match(collectionHint(order, '100', money), /200\.00 left/)
})

test('an amount is read to the cent, as the server reads it', () => {
  assert.equal(collectionHint(order, '294.004', money), collectionHint(order, '294', money))
})

test('a discount the books cannot take says why, before the click, and is not picked', () => {
  const refused = { ...order, early_discount: { ...order.early_discount, refused: 'No account for the discount.' } }
  const [whole, less] = amountChoices(refused)
  assert.deepEqual([Boolean(whole.refused), less.refused, less.until], [false, true, 'No account for the discount.'])
  assert.equal(collectionHint(refused, '294', money), 'No account for the discount.')
  assert.equal(leftAfter(refused, 294), 6)
  assert.equal(amountChoices(order)[1].refused, false)
  const choice = readFileSync(new URL('../../src/components/order/EarlyDiscountChoice.vue', import.meta.url), 'utf8')
  assert.match(choice, /:disabled="disabled \|\| choice\.refused"/)
})

for (const [end, rules] of Object.entries(UPSTREAM_WORDS)) {
  test(`every line changed at build time in ${end} is still there`, () => {
    const missed = []
    translateWords(readFileSync(new URL(`../..${end.replace('/dashboard', '')}`, import.meta.url), 'utf8'), rules, (from) => missed.push(from))
    assert.deepEqual(missed, [])
  })
}

for (const [file, model] of [['PaymentDialog', 'form.amount'], ['DeliverDialog', 'amount']]) {
  test(`${file} draws the choice once, right above the amount it fills`, () => {
    const end = `/dashboard/src/components/order/${file}.vue`
    const built = translateWords(readFileSync(new URL(`../../src/components/order/${file}.vue`, import.meta.url), 'utf8'), UPSTREAM_WORDS[end])
    assert.equal(built.match(/<EarlyDiscountChoice /g).length, 1)
    assert.match(built, new RegExp(`<EarlyDiscountChoice v-model="${model}"[^>]*/>\\s*<TextInput\\s+v-model="${model}"`))
    assert.match(built, /import EarlyDiscountChoice from '\.\/EarlyDiscountChoice\.vue'/)
    assert.match(built, /collectionHint\(order, /)
  })
}
