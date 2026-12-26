// //// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { isOffered } from '../../src/utils/neoPaymentState.js'

test('a method left on without its account is not offered', () => {
  assert.equal(isOffered({ enabled: true, missing: ['provider_account'] }), false)
})

test('a method is offered when it is on and lacks nothing', () => {
  assert.equal(isOffered({ enabled: true, missing: [] }), true)
  assert.equal(isOffered({ enabled: true }), true)
  assert.equal(isOffered({ enabled: false, missing: [] }), false)
})
