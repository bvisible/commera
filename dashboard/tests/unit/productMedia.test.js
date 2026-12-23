// //// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { discountOnNew, usedModels } from '../../src/components/product/usedUnit.js'
import { focusPoints, focusPosition, isOfKind, isUndescribed } from '../../src/data/productMedia.js'

test('a crop keeps the point chosen, the middle when none is known', () => {
  assert.equal(focusPoints().length, 9)
  assert.equal(focusPosition('Bottom Right'), 'right bottom')
  assert.equal(focusPosition(''), 'center center')
})

test('a photo without words is one to describe, and only where the words are read', () => {
  const media = { focus: 'Center', photos: [{ image: '/a.jpg', description: ' ' }, { image: '/b.jpg', description: 'A carafe' }] }

  assert.deepEqual(['/a.jpg', '/b.jpg', '/c.jpg'].map((image) => isUndescribed(media, image)), [true, false, false])
  assert.equal(isUndescribed(null, '/a.jpg'), false)
})

test('a used unit names the variant it is a copy of, without the placeholders', () => {
  const size = (item_code, name) => ({ item_code, size: name })
  const single = { title: 'Grinder', variants: [{ option: 'Standard', images: ['/g.jpg'], sizes: [size('G-1', 'One Size')] }] }
  const shirt = { title: 'Shirt', variants: [{ option: 'Red', images: [], sizes: [size('S-R-M', 'M'), size('S-R-L', 'L')] }] }

  assert.deepEqual(usedModels(single).map(({ item_code, title, image }) => [item_code, title, image]), [['G-1', 'Grinder', '/g.jpg']])
  assert.deepEqual(usedModels(shirt).map((model) => model.title), ['Red · M', 'Red · L'])
})

test('what a used unit takes off the new price', () => {
  assert.equal(discountOnNew(89, 149), 40)
  assert.deepEqual([discountOnNew(149, 149), discountOnNew(null, 149), discountOnNew(89, null)], [0, 0, 0])
})

test('a file is told from its type before it is sent; one the browser does not know goes to the server', () => {
  const file = (name, type) => ({ name, type })

  assert.deepEqual([file('a.jpg', 'image/jpeg'), file('a.heic', ''), file('a.pdf', 'application/pdf')].map((each) => isOfKind(each, 'image')), [true, true, false])
  assert.deepEqual([file('a.mp4', 'video/mp4'), file('a.png', 'image/png')].map((each) => isOfKind(each, 'video')), [true, false])
})
