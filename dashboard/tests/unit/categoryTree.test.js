//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { indexTree, matching, moveTarget, parentOptions } from '../../src/data/categoryTree.js'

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
