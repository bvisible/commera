//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'

globalThis.lang = 'fr'
const { whenTime } = await import('../../src/components/order/fulfilmentView.js')

const afternoon = new Date(2026, 11, 23, 14, 44)

test('an hour of today is written the way the language writes it, 14:44 in French', () => {
  assert.equal(whenTime('2026-12-23 14:44:00', afternoon), '14:44')
})
