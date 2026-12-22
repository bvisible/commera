//// Neoffice — added file (no upstream equivalent). A price in its field reads to the centime, and is left alone while typed.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { ref } from 'vue'
import { priceText, usePriceText } from '../../src/data/priceText.js'

test('a price reads to the centime, and a finer one whole', () => {
  assert.equal(priceText(24, 2), '24.00')
  assert.equal(priceText(8.5, 2), '8.50')
  assert.equal(priceText(0.125, 2), '0.125')
  assert.equal(priceText(1000, 0), '1000')
  assert.equal(priceText(null, 2), '')
  assert.equal(priceText('', 2), '')
})

test('what is being typed stays as typed, and the price is a number', () => {
  const price = ref(24)
  const field = usePriceText(price)
  field.start()
  field.text = '12.5'
  assert.equal(field.text, '12.5')
  assert.equal(price.value, 12.5)
  field.text = ''
  assert.equal(price.value, '')
  assert.equal(field.text, '')
  field.text = '12.5'
  field.stop()
  assert.equal(field.text, priceText(12.5))
})
