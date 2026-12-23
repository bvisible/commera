//// Neoffice — added file (no upstream equivalent): what the merchant reads beside a delivery price, and under an empty contact.
import assert from 'node:assert/strict'
import { test } from 'node:test'

Object.assign(globalThis, {
  lang: 'en',
  currency: 'CHF',
  number_format: "#'###.##",
  currency_symbols: { CHF: 'CHF' },
  money_formats: { CHF: { precision: 2, fraction_precision: 2 } },
  date_formats: {},
})
const { beforeTaxLabel, freeFromLabel, typedAmount } = await import('../../src/data/deliverySums.js')
const { contactHint } = await import('../../src/data/contactHint.js')

test('a rule typed before tax says the sum a buyer reads, and its own', () => {
  assert.equal(
    freeFromLabel({ shown: 108.1, net: 100 }),
    'Free from CHF108.10 tax included (CHF100 before tax in the rule)',
  )
  assert.equal(freeFromLabel({ shown: 100, net: 100 }), 'Free from CHF100')
})

test('the sum before tax is said only where the prices hold the tax', () => {
  assert.equal(beforeTaxLabel(92.5, true), 'CHF92.50 before tax')
  assert.equal(beforeTaxLabel(92.5, false), '')
  assert.equal(beforeTaxLabel(0, true), '')
})

test('an amount is read as a Swiss merchant types it, and never as zero when it is no amount', () => {
  assert.equal(typedAmount('99,90'), 99.9)
  assert.equal(typedAmount("1'000.50"), 1000.5)
  assert.equal(typedAmount(' 1 250 '), 1250)
  assert.equal(typedAmount(100), 100)
  assert.equal(typedAmount(''), 0)
  for (const text of ['1,000', '1.000', '1,000.50', 'abc', '-5', '100.-']) assert.ok(Number.isNaN(typedAmount(text)), text)
})

test('under an empty contact field, what the shop shows and whose it is', () => {
  const firm = { company: 'Example Ltd', email: 'firm@example.test', phone: '+41 21 000 00 02', page: null }

  assert.equal(contactHint('contact_email', '', firm), 'Your shop shows firm@example.test, from the company Example Ltd.')
  assert.equal(contactHint('contact_phone', null, firm), 'Your shop shows +41 21 000 00 02, from the company Example Ltd.')
  assert.equal(contactHint('contact_email', 'shop@example.test', firm), '')
  assert.equal(contactHint('contact_email', '', undefined), '')
})

test('a shop that shows no email or no number is told so', () => {
  const nothing = { company: 'Example Ltd', email: null, phone: null, page: '/contact' }

  assert.match(contactHint('contact_email', ' ', nothing), /has to give one/)
  assert.equal(contactHint('contact_phone', '', nothing), 'Your shop sends its visitors to its contact page.')
  assert.equal(contactHint('contact_phone', '', { ...nothing, email: 'shop@example.test', page: null }), 'Your shop shows no phone number.')
  assert.equal(contactHint('contact_phone', '', { ...nothing, page: null }), '')
})
