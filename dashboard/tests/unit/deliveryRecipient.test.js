//// Neoffice — added file (no upstream equivalent): who the shop's own label, and the address copied from an order, are for.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { addressedTo } from '../../src/components/order/deliveryRecipient.js'

const order = { name: 'SAL-ORD-1', customer: 'Marie Rochat', phone: '+41790000001' }

test('a gift is addressed to the name and the phone typed for it', () => {
  const gift = { ...order, recipient: 'Lou Berger', recipient_phone: '+41790000002' }

  assert.deepEqual(addressedTo(gift), { ...gift, customer: 'Lou Berger', phone: '+41790000002' })
})

test('any other order is addressed to its customer, with the phone the page shows', () => {
  assert.deepEqual(addressedTo({ ...order, recipient: null, recipient_phone: null }), {
    ...order,
    recipient: null,
    recipient_phone: null,
  })
  assert.equal(addressedTo({ ...order, recipient: 'Lou Berger' }).phone, order.phone)
  assert.equal(addressedTo(undefined), undefined)
})
