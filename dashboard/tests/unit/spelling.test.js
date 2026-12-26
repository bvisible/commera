//// Neoffice — added file (no upstream equivalent): a name typed in the page is found in every way it is written.
import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { indexTree, matching } from '../../src/data/categoryTree.js'
import { finder } from '../../src/data/spelling.js'
import { loadNeofficeTheme } from '../../src/utils/neofficeChrome.js'

const TREE = indexTree([
  { name: 'Plats', parent: null, title: 'Plats' },
  { name: 'Rösti', parent: 'Plats', title: 'Rösti' },
  { name: 'Desserts', parent: null, title: 'Desserts' },
])

// The rule itself is neoffice_theme's, held to its own examples there: here, that the page asks it.
const RULE = { finder: (search) => (...texts) => search === 'roesti' && texts.some((text) => text?.includes('Rösti')) }

afterEach(() => delete globalThis.neoffice)

test('the rule of the theme decides where it is on the page', () => {
  globalThis.neoffice = { spellings: RULE }

  assert.equal(finder('roesti')('Rösti maison'), true)
  assert.equal(finder('roesti')('Soupe'), false)
})

test('letter for letter on a site without the theme', () => {
  assert.equal(finder(' RÖSTI ')('Zz', 'Rösti maison'), true)
  assert.equal(finder('roesti')('Rösti maison'), false)
  assert.equal(finder('zz')(null, undefined), false)
})

test('the tree of the categories shows a name written another way, and the way to it', () => {
  globalThis.neoffice = { spellings: RULE }

  assert.deepEqual([...matching(TREE, 'roesti')].sort(), ['Plats', 'Rösti'])
  assert.equal(matching(TREE, '  '), null)
})

test('the page takes the accent and the script of the theme, where the server names them', () => {
  const asked = []
  const page = { createElement: () => ({}), head: { appendChild: (each) => asked.push(each.src ?? 'the accent') } }
  loadNeofficeTheme({ spellings_script: '' }, page)
  loadNeofficeTheme({}, page)
  assert.deepEqual(asked, [])

  loadNeofficeTheme({ neoffice_theme: true, spellings_script: '/assets/neoffice_theme/js/spellings.js?v=1' }, page)
  assert.deepEqual(asked, ['the accent', '/assets/neoffice_theme/js/spellings.js?v=1'])
})
