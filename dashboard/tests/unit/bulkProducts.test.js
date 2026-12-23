//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { bulkMenu, hasMoreToSay, pointsText, reportTitle } from '../../src/components/product/bulkProducts.js'

const done = { action: 'publish', status: 'done', changed: 6, aside: [], notes: [] }

test('the menu opens the window of each action, in the order of the board', () => {
  const opened = []
  const menu = bulkMenu({ open: (kind) => opened.push(kind), changeCollection: (mode) => opened.push(mode), noneOnline: false })
  menu.flatMap((group) => group.options).forEach((option) => option.onClick())
  assert.deepEqual(opened, ['publish', 'unpublish', 'add', 'remove', 'category', 'brand', 'price', 'google_category', 'google_shopping', 'labels'])
})

test('nothing online leaves nothing to unpublish', () => {
  const options = (noneOnline) => bulkMenu({ open() {}, changeCollection() {}, noneOnline })[0].options
  assert.equal(options(true)[1].disabled, true)
  assert.equal(options(false)[1].disabled, false)
})

test('a row says what the product lacks', () => {
  assert.equal(pointsText(['price', 'photo']), 'No price · No photo')
  assert.equal(pointsText(['barcode', 'google_category']), 'No barcode · No Google category')
  assert.equal(pointsText(undefined), '')
})

test('a report says what was done, one product or several', () => {
  assert.equal(reportTitle(done), '6 products published')
  assert.equal(reportTitle({ ...done, changed: 1 }), '1 product published')
  assert.equal(reportTitle({ ...done, action: 'brand' }), '6 products changed')
  assert.equal(reportTitle({ ...done, status: 'running' }), 'Work in progress')
})

test('only a report with something left to read stays open', () => {
  assert.equal(hasMoreToSay(done), false)
  assert.equal(hasMoreToSay({ ...done, aside: [{ item: 'A' }] }), true)
  assert.equal(hasMoreToSay({ ...done, status: 'stopped' }), true)
})
