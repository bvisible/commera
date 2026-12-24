//// Neoffice — added file (no upstream equivalent): the figures of a chart and a discount's limit, as a Swiss shop reads them.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

// boot.js reads `globalThis` once at import, so the boot keys are set before the module loads.
Object.assign(globalThis, { lang: 'fr', currency: 'CHF', number_format: "#'###.##", currency_symbols: { CHF: 'CHF' } })
const { chartFigure } = await import('../../src/data/format.js')

// discounts.js reads the server through the build's own imports: its two functions are taken from its text.
const source = readFileSync(new URL('../../src/data/discounts.js', import.meta.url), 'utf8')
const [functions] = source.match(/const usesInTotal[\s\S]*?\nexport function limitLines[\s\S]*?\n}\n/)
const say = (text, values = []) => text.replace(/\{(\d)\}/g, (_, index) => values[index])
const limitLines = new Function('__', `${functions.replace('export ', '')} return limitLines`)(say)

test("a chart writes its figures with the site's separators, not the browser's", () => {
  assert.equal(chartFigure(2633), "2'633")
  assert.equal(chartFigure(4404.3, 1), "4'404.3")
  assert.match(chartFigure(2500, 1, true), /^2\.5\s?k$/i)
})

test('a discount used once at most is said in the singular', () => {
  assert.deepEqual(limitLines({ usage_limit: '1' }), ['1 use in total'])
  assert.deepEqual(limitLines({ usage_limit: 20 }), ['20 uses in total'])
  assert.deepEqual(limitLines({ usage_limit: 0 }), [])
})
