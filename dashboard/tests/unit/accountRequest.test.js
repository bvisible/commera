//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { originOf, reasonsText, receivedText, sayReceived, sayRefused, termsText } from '../../src/components/neo/accountRequest.js'

const NOW = new Date(2026, 11, 24, 0, 30)

test('a request of today gives its time, one of yesterday says so, an older one gives its day', () => {
  assert.match(receivedText('2026-12-24 00:12:00', NOW), /^today, .*12/)
  // Half an hour ago, and yesterday all the same.
  assert.match(receivedText('2026-12-23 23:58:41', NOW), /^yesterday, .*58/)
  assert.doesNotMatch(receivedText('2026-12-22 23:58:41', NOW), /today|yesterday|58/)
  assert.equal(receivedText(null, NOW), '—')
})

test('a day takes its preposition in a sentence, today and yesterday have none', () => {
  assert.match(sayReceived('2026-12-23 10:00:00', NOW), /^received yesterday, /)
  assert.match(sayReceived('2026-12-02 10:00:00', NOW), /^received on /)
  assert.match(sayRefused('2026-12-24 00:10:00', NOW), /^refused today, /)
  assert.match(sayRefused('2025-12-02 10:00:00', NOW), /^refused on /)
})

test('where a request comes from and why it looks like a customer are said in words', () => {
  assert.equal(originOf('link'), 'Opening link')
  assert.equal(reasonsText(['name', 'tax']), 'same company name, same VAT number')
})

test('a group that may not pay on an invoice has no delay to announce', () => {
  assert.equal(termsText({ terms: '30 days net', first_order: 'transfer_first' }), '30 days net · first order by bank transfer, then on an invoice')
  assert.equal(termsText({ terms: '10 days net', first_order: 'invoice_now' }), '10 days net · on an invoice from the first order')
  assert.equal(termsText({ terms: null, first_order: null }), 'No order on an invoice for this group.')
})
