// //// Neoffice — added file (no upstream equivalent). What a merchant types in a field of money or of points.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { Formatter } from '../../../packages/storefront/formatter.js'
import { readMarks, readNumber } from '../../src/data/typedNumber.js'

const FORMATS = ['#,###.##', '#.###,##', "#'###.##", '# ###.##', '# ###,##', '#,##,###.##', '#,###', '#.###']
const writer = (number_format) => {
  const formatter = new Formatter({ language: 'en', number_format, store_currency: 'CHF', currency_symbols: {}, money_formats: {} })
  return (value, digits) => formatter.number(value, digits)
}

test('an amount the screen wrote is read back as it is, in every number format', () => {
  for (const format of FORMATS) {
    const write = writer(format)
    const { group } = readMarks(write)
    for (const amount of [5, 25, 500, 1000, 2000, 12345, 250000, 1234567]) {
      assert.equal(readNumber(write(amount, 2), { group }), amount, `${format}: ${write(amount, 2)}`)
    }
  }
})

test('the marks of a format are found, with one for the decimals even where it has none', () => {
  assert.deepEqual(readMarks(writer("#'###.##")), { group: "'", decimal: '.' })
  assert.deepEqual(readMarks(writer('#.###,##')), { group: '.', decimal: ',' })
  assert.deepEqual(readMarks(writer('#,###')), { group: ',', decimal: '.' })
  assert.deepEqual(readMarks(writer('#.###')), { group: '.', decimal: ',' })
})

test('an amount is read as people write it here', () => {
  for (const [typed, amount] of [['1500', 1500], ["1'500.00", 1500], ['1’500', 1500], ['1 500,50', 1500.5], ['1.500,00', 1500], ['1,500.00', 1500], ['12.5', 12.5], ['12,5', 12.5], ['0.05', 0.05]]) {
    assert.equal(readNumber(typed, { group: "'" }), amount, typed)
  }
})

test('what reads two ways, or not at all, is no number', () => {
  for (const typed of ['1.500', '1,500', '1,2,3', '12.345', 'fifty', '', null, undefined, '-5', '1.', '.5']) {
    assert.ok(Number.isNaN(readNumber(typed, { group: "'" })), String(typed))
  }
  assert.equal(readNumber('1,500', { group: ',' }), 1500)
  assert.equal(readNumber('1.500', { group: '.' }), 1500)
})

test('the points a franc earns keep four decimals', () => {
  assert.equal(readNumber('0.3333', { group: "'", decimals: 4 }), 0.3333)
  assert.equal(readNumber('0,3333', { group: '.', decimals: 4 }), 0.3333)
  assert.equal(readNumber('1,333', { group: '.', decimals: 4 }), 1.333)
})
