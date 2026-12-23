//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'

globalThis.lang = 'fr'
const { deliveryLine } = await import('../../src/components/order/returnRequest.js')

test('a date that ends with a dot of its own does not end its sentence with two', () => {
  const year = new Date().getUTCFullYear()
  const said = deliveryLine({ status: 'requested', delivered_on: `${year}-12-23 10:00:00`, last_return_date: `${year + 1}-01-22` })
  assert.match(said, /23 déc\. /)
  assert.doesNotMatch(said, /\.\./)
})
