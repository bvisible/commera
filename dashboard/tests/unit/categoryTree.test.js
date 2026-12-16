//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  dropTarget,
  dropZone,
  indexTree,
  keyTarget,
  matching,
  moveTarget,
  parentOptions,
} from '../../src/data/categoryTree.js'

// As neoffice_theme.shop_categories.get_categories answers: depth first, siblings in the shop's order.
const NODES = [
  { name: 'Products', parent: null, title: 'Products' },
  { name: 'Tents', parent: 'Products', title: 'Tents' },
  { name: 'Chairs', parent: 'Products', title: 'Chairs' },
  { name: 'Armchairs', parent: 'Chairs', title: 'Armchairs' },
  { name: 'Services', parent: null, title: 'Services' },
]

test('the tree keeps the order the server gave', () => {
  const tree = indexTree(NODES)

  assert.deepEqual(tree.roots, ['Products', 'Services'])
  assert.deepEqual(tree.children.get('Products'), ['Tents', 'Chairs'])
  assert.deepEqual(tree.children.get('Armchairs'), [])
})

test('moving up goes before the previous sibling, moving down after the next one', () => {
  const tree = indexTree(NODES)

  assert.deepEqual(moveTarget(tree, 'root', 'Chairs', -1), { name: 'Chairs', parent: 'Products', before: 'Tents' })
  assert.deepEqual(moveTarget(tree, 'root', 'Tents', 1), { name: 'Tents', parent: 'Products', before: null })
  assert.deepEqual(moveTarget(tree, 'root', 'Products', 1), { name: 'Products', parent: 'root', before: null })
})

test('the first cannot move up, nor the last down', () => {
  const tree = indexTree(NODES)

  assert.equal(moveTarget(tree, 'root', 'Tents', -1), null)
  assert.equal(moveTarget(tree, 'root', 'Services', 1), null)
})

test('a category cannot be filed under itself or what it holds', () => {
  const tree = indexTree(NODES)

  assert.deepEqual(parentOptions(tree, 'root', 'Chairs', 'First level'), [
    { label: 'First level', value: 'root' },
    { label: 'Products', value: 'Products' },
    { label: '– Tents', value: 'Tents' },
    { label: 'Services', value: 'Services' },
  ])
})

test('every category can hold a new one', () => {
  const values = parentOptions(indexTree(NODES), 'root', null, 'First level').map((option) => option.value)

  assert.deepEqual(values, ['root', 'Products', 'Tents', 'Chairs', 'Armchairs', 'Services'])
})

test('a search keeps the way to each match', () => {
  const tree = indexTree(NODES)

  assert.deepEqual([...matching(tree, 'arm')].sort(), ['Armchairs', 'Chairs', 'Products'])
  assert.equal(matching(tree, '  '), null)
})

test('where a row is dragged over says where the drop lands', () => {
  assert.equal(dropZone(0.1), 'before')
  assert.equal(dropZone(0.5), 'inside')
  assert.equal(dropZone(0.9), 'after')
})

test('a category dropped before, after or inside another is told to the server as such', () => {
  const tree = indexTree(NODES)

  assert.deepEqual(dropTarget(tree, 'root', 'Services', 'Tents', 'before'), {
    name: 'Services',
    parent: 'Products',
    before: 'Tents',
  })
  assert.deepEqual(dropTarget(tree, 'root', 'Services', 'Tents', 'after'), {
    name: 'Services',
    parent: 'Products',
    before: 'Chairs',
  })
  assert.deepEqual(dropTarget(tree, 'root', 'Tents', 'Products', 'after'), {
    name: 'Tents',
    parent: 'root',
    before: 'Services',
  })
  assert.deepEqual(dropTarget(tree, 'root', 'Services', 'Chairs', 'inside'), {
    name: 'Services',
    parent: 'Chairs',
    before: null,
  })
})

test('a drop into itself, into what it holds or onto its own place moves nothing', () => {
  const tree = indexTree(NODES)

  assert.equal(dropTarget(tree, 'root', 'Chairs', 'Chairs', 'inside'), null)
  assert.equal(dropTarget(tree, 'root', 'Chairs', 'Armchairs', 'before'), null)
  assert.equal(dropTarget(tree, 'root', 'Tents', 'Chairs', 'before'), null)
  assert.equal(dropTarget(tree, 'root', 'Chairs', 'Tents', 'after'), null)
  assert.equal(dropTarget(tree, 'root', 'Armchairs', 'Chairs', 'inside'), null)
})

test('the arrows move among the siblings, into the one above, or out to the level of the parent', () => {
  const tree = indexTree(NODES)

  assert.deepEqual(keyTarget(tree, 'root', 'Chairs', 'up'), { name: 'Chairs', parent: 'Products', before: 'Tents' })
  assert.deepEqual(keyTarget(tree, 'root', 'Tents', 'down'), { name: 'Tents', parent: 'Products', before: null })
  assert.deepEqual(keyTarget(tree, 'root', 'Chairs', 'in'), { name: 'Chairs', parent: 'Tents', before: null })
  assert.deepEqual(keyTarget(tree, 'root', 'Chairs', 'out'), { name: 'Chairs', parent: 'root', before: 'Services' })
  assert.equal(keyTarget(tree, 'root', 'Tents', 'in'), null)
  assert.equal(keyTarget(tree, 'root', 'Products', 'out'), null)
})
