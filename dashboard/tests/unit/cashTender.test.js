//// Neoffice — added file (no upstream equivalent). The rules every cash block shares (design system readme §6.27).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { COINS, NOTES, changeOf, pressKey, quickAmounts, readAmount, writePieces } from '../../src/components/neo/cashTender.js'

test('what goes back is the surplus to the 5 centimes, never below zero', () => {
  assert.equal(changeOf(10000, 6200), 3800)
  assert.equal(changeOf(2000, 1557), 445)
  assert.equal(changeOf(6000, 6200), 0)
  assert.equal(changeOf(6200, 6200), 0)
})

test('the round amounts leave out the notes of the tray, and bring them back with the keypad', () => {
  assert.deepEqual(quickAmounts(6200), [6200, 7000])
  assert.deepEqual(quickAmounts(51075), [51075, 52000, 55000, 60000])
  assert.deepEqual(quickAmounts(1560), [1560])
  assert.deepEqual(quickAmounts(1560, { withNotes: true }), [1560, 2000, 5000, 10000])
})

test('the tray holds the Swiss notes and coins', () => {
  assert.deepEqual(NOTES, [1000, 2000, 5000, 10000, 20000, 100000])
  assert.deepEqual(COINS, [500, 200, 100, 50, 20, 10, 5])
})

test('several pieces are said the largest first, one alone is not', () => {
  assert.equal(writePieces({ 2000: 2, 5000: 1, 10: 1 }), '50 + 2 × 20 + 10 ct')
  assert.equal(writePieces({ 5000: 1 }), '')
  assert.equal(writePieces({}), '')
})

test('a typed figure keeps its cents after a point or a comma', () => {
  assert.equal(readAmount('62,50'), 6250)
  assert.equal(readAmount('CHF 62.5'), 6250)
  assert.equal(readAmount(''), 0)
})

test('the pad writes one point and two decimals at most', () => {
  assert.equal(['6', '2', '.', '5', '.', '0', '9'].reduce(pressKey, ''), '62.50')
  assert.equal(pressKey('', '.'), '0.')
  assert.equal(pressKey('62', 'back'), '6')
})
