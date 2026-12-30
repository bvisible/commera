// //// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { hasKeys, isOffered, listOwnFields } from '../../src/utils/neoPaymentState.js'

test('a method left on without its account is not offered', () => {
  assert.equal(isOffered({ enabled: true, missing: ['provider_account'] }), false)
})

test('a method is offered when it is on and lacks nothing', () => {
  assert.equal(isOffered({ enabled: true, missing: [] }), true)
  assert.equal(isOffered({ enabled: true }), true)
  assert.equal(isOffered({ enabled: false, missing: [] }), false)
})

const card = (...fields) => ({ read_only: false, groups: [{ label: 'One', fields }] })
const secret = { fieldname: 'private_key', is_secret: true }
const plain = (fieldname) => ({ fieldname, is_secret: false })

test('a gateway asks each of its keys in one place', () => {
  const stripe = card(plain('public_key'), secret, plain('mode'))
  assert.equal(hasKeys(stripe), true)
  assert.deepEqual(listOwnFields(stripe), [])
})

test('a method without a secret keeps its fields in its window, its customer group apart', () => {
  const transfer = card(plain('instructions'), plain('only_customer_group'))
  assert.equal(hasKeys(transfer), false)
  assert.deepEqual(listOwnFields(transfer).map((field) => field.fieldname), ['instructions'])
  assert.deepEqual(listOwnFields({ ...transfer, read_only: true }), [])
})

test('an account connected in Neoffice leaves nothing to fill in here', () => {
  const connected = { read_only: false, groups: [], connection: { is_connected: true } }
  assert.equal(hasKeys(connected), false)
  assert.deepEqual(listOwnFields(connected), [])
})
