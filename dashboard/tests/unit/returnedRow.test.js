//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { translateWords, UPSTREAM_WORDS } from '../../sharedWords.js'

// The row « Returned » of an order as it is built: where it leads, and the number it says.
function row(note) {
  const source = readFileSync(new URL('../../src/pages/OrderDetail.vue', import.meta.url), 'utf8')
  const built = translateWords(source, UPSTREAM_WORDS['/dashboard/src/pages/OrderDetail.vue'] ?? [])
  const [, href, text] = built.match(/<a v-for="note in order\.returns\?\.notes"[^>]*:href="([^"]*)"[^>]*>\s*\{\{ (.*?) \}\}/)
  const read = (code) => new Function('note', 'erpnextLink', '__', `return ${code}`)(note, (...link) => link.join(' '), (words, [name]) => words.replace('{0}', name))
  return [read(href), read(text)]
}

test('a return opens its record, where the journey of the piece is', () => {
  assert.deepEqual(row({ name: 'DN-2', docstatus: 1, record: 'CRT-1' }), ['Customer Return CRT-1', 'Returned · CRT-1'])
})

test('without a record, or while it is a draft, it opens the note of the goods', () => {
  assert.deepEqual(row({ name: 'DN-2', docstatus: 1, record: null }), ['Delivery Note DN-2', 'Returned · DN-2'])
  assert.deepEqual(row({ name: 'DN-2', docstatus: 0, record: null }), ['Delivery Note DN-2', 'Review return draft · DN-2'])
})
