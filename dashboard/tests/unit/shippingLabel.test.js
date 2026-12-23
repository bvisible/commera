//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  firstService,
  keepAllowed,
  priceLines,
  readKilos,
  shownStamps,
  sumOf,
  tierOf,
} from '../../src/components/order/shippingLabel.js'

const ECONOMY = {
  code: 'PostPac Economy',
  title: 'PostPac Economy',
  sizes: ['A5', 'A6', 'A7'],
  tiers: [
    { up_to: 2, price: 9 },
    { up_to: 10, price: 12 },
  ],
  options: [
    { code: 'si', label: 'Signature', price: 1.5 },
    { code: 'man', label: 'Manual processing', price: 4 },
  ],
  instructions: [{ code: 'zaw3211', label: 'Upper floor' }],
}
const BULKY = { ...ECONOMY, code: 'Bulky goods Economy', sizes: ['A6'], options: [ECONOMY.options[0]], instructions: [] }

test('a weight is read with a comma or a point, and nothing else is a weight', () => {
  assert.deepEqual([' 1,4 ', '1.4', '', 'abc', '-2', null, '0'].map(readKilos), [1.4, 1.4, 0, 0, 0, 0, 0])
})

test('a parcel is priced by its weight, the limit included', () => {
  assert.deepEqual(
    [0, 2, 2.001, 10].map((kilos) => tierOf(ECONOMY, kilos).price),
    [9, 9, 12, 12],
  )
  assert.equal(tierOf(ECONOMY, 10.5), null)
})

test('the lines of the price add up to the centime', () => {
  const lines = priceLines(ECONOMY, 1.4, ['si', 'man', 'unknown'])
  assert.deepEqual(
    lines.map((line) => line.amount),
    [9, 1.5, 4],
  )
  assert.equal(sumOf(lines), 14.5)
  assert.equal(sumOf([{ amount: 0.1 }, { amount: 0.2 }]), 0.3)
  assert.equal(priceLines(ECONOMY, 31, []), null)
})

test("the window opens on the buyer's choice, else on the first service", () => {
  assert.equal(firstService([ECONOMY, { ...BULKY, chosen_by_buyer: true }]).code, BULKY.code)
  assert.equal(firstService([ECONOMY, BULKY]).code, ECONOMY.code)
  assert.equal(firstService([]), null)
})

test('another service keeps only the size and the options it takes', () => {
  const ticked = { size: 'A5', options: ['si', 'man'], instructions: ['zaw3211'] }
  assert.deepEqual(keepAllowed(BULKY, ticked), { size: 'A6', options: ['si'], instructions: [] })
  assert.deepEqual(keepAllowed(ECONOMY, ticked), ticked)
})

test('the suggested stamps come first, and the chosen one never disappears', () => {
  const stamp = (code, up_to) => ({ code, up_to })
  const catalogue = { stamps: [stamp('B', 0.5), stamp('R', 1), stamp('A+', 0.5), stamp('light', 0.1)], suggested: ['A+', 'B'] }
  const codes = (...args) => shownStamps(catalogue, 0.2, ...args).map((entry) => entry.code)
  assert.deepEqual(codes(false, 'A+'), ['A+', 'B'])
  assert.deepEqual(codes(true, 'A+'), ['A+', 'B', 'R'])
  assert.deepEqual(codes(false, 'R'), ['A+', 'B', 'R'])
})
