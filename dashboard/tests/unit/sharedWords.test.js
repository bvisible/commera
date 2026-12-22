//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'
import { SHARED_WORDS, translateWords } from '../../sharedWords.js'

const ROOTS = ['../../node_modules/@framework/ui/src', '../../node_modules/frappe-ui/src'].map((path) => new URL(path, import.meta.url))

function read(end) {
  const file = ROOTS.map((root) => new URL(`${root.href}${end}`)).find((url) => existsSync(url))
  return file && readFileSync(file, 'utf8')
}

for (const [end, rules] of Object.entries(SHARED_WORDS)) {
  test(`every English word replaced in ${end} is still there`, (t) => {
    const code = read(end)
    if (!code) return t.skip('the shared packages are not installed here')
    const missed = []
    const translated = translateWords(code, rules, (from) => missed.push(from))
    assert.deepEqual(missed, [])
    assert.notEqual(translated, code)
  })
}

test('an operator keeps its value and says its label in the reader’s language', () => {
  const [head, label] = SHARED_WORDS['/components/Filter/operators.ts']
  const source = 'const STRING_TYPES = [];\nconst op = (value, label) => ({\n  label,\n  value,\n});\nreturn op("like", "Like");'
  const make = new Function('__', translateWords(source, [head, label]))
  const option = make((word, _values, context) => `${word}/${context}`)
  assert.equal(option.value, 'like')
  assert.equal(option.label, 'Like/Filter operator')
})
