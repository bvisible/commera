//// Neoffice — added file (no upstream equivalent).
// A frame named like a class of the shared sheet takes that sheet's drawing.
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import test from 'node:test'

const SOURCE = new URL('../../src/', import.meta.url)
const read = (path) => readFileSync(new URL(path, SOURCE), 'utf8')
const classesOf = (css) => new Set([...css.matchAll(/\.(neo-[\w-]+)/g)].map((found) => found[1]))

test('a class of a component’s own style bears no name of the shared sheet', () => {
  const sheets = readdirSync(new URL('neoffice/', SOURCE)).filter((name) => name.endsWith('.css'))
  const shared = classesOf(sheets.map((name) => read(`neoffice/${name}`)).join('\n'))
  assert.ok(shared.has('neo-pick'), 'the shared sheet is read')
  const clashes = []
  for (const path of readdirSync(SOURCE, { recursive: true }).filter((name) => name.endsWith('.vue'))) {
    for (const [, style] of read(path).matchAll(/<style scoped>([\s\S]*?)<\/style>/g)) {
      for (const name of classesOf(style)) if (shared.has(name)) clashes.push(`${path}: .${name}`)
    }
  }
  assert.deepEqual(clashes, [])
})
