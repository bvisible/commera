import assert from 'node:assert/strict'
import { test } from 'node:test'
import { errorMessage, isStaleWrite } from '../../src/data/errors.js'

test('a save refused over a page that changed elsewhere reads as stale', () => {
  const refusal = new Error('TimestampMismatchError: This page changed elsewhere. Reload to continue.')
  assert.equal(isStaleWrite(Object.assign(refusal, { type: 'TimestampMismatchError' })), true)
  assert.equal(isStaleWrite(new Error('TimestampMismatchError: This page changed elsewhere.')), true)
  assert.equal(errorMessage(refusal), 'This page changed elsewhere. Reload to continue.')
})

test('other refusals and no error are not stale', () => {
  assert.equal(isStaleWrite(Object.assign(new Error('ValidationError: Bad layout'), { type: 'ValidationError' })), false)
  assert.equal(isStaleWrite(null), false)
  assert.equal(isStaleWrite(undefined), false)
})

test('a server crash reads as the fallback, never as an exception name', () => {
  assert.equal(errorMessage(new Error('ConnectionError (Traceback)'), 'Try again.'), 'Try again.')
  assert.equal(errorMessage(new Error('ValidationError: Enter a price above zero.'), 'Try again.'), 'Enter a price above zero.')
  //// Neoffice — a class name alone tells no more than one with its traceback.
  assert.equal(errorMessage(new Error('DataError'), 'Try again.'), 'Try again.')
})

//// Neoffice — Frappe 16 sends the space before a French colon as « &nbsp; », and a screen showed it so.
test('a refusal reads as it was written, not as it was sent', () => {
  assert.equal(errorMessage(new Error('ValidationError: Retour payant&nbsp;: Smith &amp; Fils')), 'Retour payant\u00a0: Smith & Fils')
  // A toast draws what it is given as HTML: what somebody typed as a link must not become one there.
  assert.equal(errorMessage(new Error('&lt;a href="https://x"&gt;Sign in&lt;/a&gt;')), '&lt;a href="https://x"&gt;Sign in&lt;/a&gt;')
})

//// Neoffice — « Failed to fetch », in English, on a French dashboard
test("a request that reached nobody is said in the shop's words, whatever the browser", () => {
  for (const words of ['Failed to fetch', 'NetworkError when attempting to fetch resource.', 'Load failed']) {
    assert.equal(errorMessage(new TypeError(words)), 'Could not reach the store. Check your connection and try again.')
  }
})
