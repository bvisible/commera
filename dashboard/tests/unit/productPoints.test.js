// //// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { pointsSentence, productPoints } from '../../src/data/productPoints.js'

const photo = (description) => ({ image: `/${description || 'none'}.jpg`, description })
const product = ({ missing = [], feed = { is_on: true }, photos = [photo('A carafe')], sheet = {}, codes = 1 } = {}) => ({
  sheet,
  media: photos.length ? { page: { focus: 'Center', photos } } : {},
  google: { missing, feed, barcodes: Array.from({ length: codes }, (_, index) => ({ item_code: `C-${index}`, barcode: '' })) },
})
const ids = (given) => productPoints(product(given)).points.map((point) => point.id)

test('what is missing is listed with where it is filled, the rest is counted', () => {
  const lacks = productPoints(product({ missing: ['barcode'], photos: [photo('A carafe'), photo('')] }))

  assert.deepEqual(lacks.points.map(({ id, tab, field }) => [id, tab ?? field]), [['barcode', 'barcode'], ['words', 'photos']])
  assert.equal(lacks.inOrder, 6)
  assert.equal(pointsSentence(lacks), '2 points to complete, 6 in order')
})

test('a product Google does not get is asked nothing for Google', () => {
  const missing = ['price', 'barcode', 'google_category']

  for (const given of [{ feed: { is_on: false } }, { feed: { is_on: true, leaves_category_out: true } }, { sheet: { kept_out_of_google: true } }]) {
    assert.deepEqual(ids({ missing, ...given }), ['price'])
  }
  assert.deepEqual(ids({ missing, sheet: { kept_out_of_google: null } }), missing)
})

test('a product without a photo is asked for one, not for its words', () => {
  const lacks = productPoints(product({ missing: ['photo'], photos: [], feed: {} }))

  assert.deepEqual([lacks.points.map((point) => point.id), lacks.inOrder], [['photo'], 4])
})

test('the price is filled on the variants when there are several', () => {
  const tab = (codes) => productPoints(product({ missing: ['price'], codes })).points[0].tab

  assert.deepEqual([tab(1), tab(3)], ['price', 'variants'])
})

test('a title another product has is changed among the details', () => {
  const [point] = productPoints(product({ missing: ['title'] })).points

  assert.deepEqual([point.id, point.tab], ['title', 'details'])
})

test('nothing missing is said', () => {
  assert.equal(pointsSentence(productPoints(product())), 'Nothing to complete, everything is in order.')
})
