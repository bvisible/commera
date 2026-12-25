//// Neoffice — added file (no upstream equivalent): the screens where an amount is read or typed show its centimes; the totals of the home and the analytics stay in whole francs.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { translateWords, UPSTREAM_WORDS } from '../../sharedWords.js'

// The boot payload of a Swiss shop: the symbol first and no space, apostrophes between the thousands.
Object.assign(globalThis, {
  lang: 'fr',
  currency: 'CHF',
  number_format: "#'###.##",
  currency_symbols: { CHF: 'CHF' },
  money_formats: { CHF: { precision: 2, fraction_precision: 2 } },
  date_formats: {},
})
const format = await import('../../src/data/format.js')

const sourceOf = (file) => readFileSync(new URL(`../../src/${file}`, import.meta.url), 'utf8')

// What a screen writes an amount with is what it imports from data/format, under the name it gives it there.
// The test hands back those very functions, so it follows the import and not a copy of it.
function moneyFunctionsOf(file) {
  const [, names] = sourceOf(file).match(/import \{([^}]+)\} from '(?:\.{1,2}\/)+(?:data\/)?format'/)
  return Object.fromEntries(
    names.split(',').map((part) => part.trim()).filter(Boolean).map((part) => {
      const [name, local = name] = part.split(/\s+as\s+/)
      return [local, format[name]]
    }),
  )
}

// Where an amount is read exactly or typed: a customer's file and list, the products, the discounts, a payment just
// recorded, the search, the delivery bands.
const SCREENS_WITH_CENTIMES = [
  'pages/CustomerDetail.vue',
  'pages/Customers.vue',
  'pages/Products.vue',
  'pages/Discounts.vue',
  'pages/OrderDetail.vue',
  'components/discounts/DiscountSummary.vue',
  'components/settings/ShippingRuleTable.vue',
  'data/deliveryOptions.js',
]

for (const file of SCREENS_WITH_CENTIMES) {
  test(`${file} writes an amount to the centime`, () => {
    const { money, moneyIn } = moneyFunctionsOf(file)
    const write = money ?? ((amount) => moneyIn(amount, 'CHF')) // an order names its own currency

    assert.equal(write(26.9), 'CHF26.90')
    assert.equal(write(19.9), 'CHF19.90')
    assert.equal(write(1234.5), "CHF1'234.50")
    assert.equal(write(27), 'CHF27')
  })
}

test('the prices of the products being added read as in the list they join, a round one included', () => {
  for (const file of [
    'components/import/steps/ErpnextPickStep.vue',
    'components/neo/AddProductChoice.vue',
  ]) {
    const { money } = moneyFunctionsOf(file)

    assert.equal(money(38), 'CHF38.00', file)
    assert.equal(money(12.5), 'CHF12.50', file)
  }
})

test('the review of a file reads the same prices: its import is changed at build time', () => {
  const [path] = Object.keys(UPSTREAM_WORDS).filter((name) => name.endsWith('/ReviewStep.vue'))
  const missed = []
  const built = translateWords(sourceOf('components/import/steps/ReviewStep.vue'), UPSTREAM_WORDS[path], (from) => missed.push(from))

  assert.deepEqual(missed, [])
  assert.match(built, /import \{ fullMoney as money \} from '..\/..\/..\/data\/format'/)
})

test('a price or a price range in the products list keeps its centimes', () => {
  for (const file of ['pages/Products.vue']) {
    const { priceRange } = moneyFunctionsOf(file)

    assert.equal(priceRange(19.9, 19.9), 'CHF19.90')
    assert.equal(priceRange(19.9, 24.5), 'CHF19.90 – CHF24.50')
    assert.equal(priceRange(20, 25), 'CHF20.00 – CHF25.00')
    assert.equal(priceRange(null, null), 'No price')
  }
})

test("a discount used by a customer is written with the screen's own function, not the whole-franc default", () => {
  const source = sourceOf('pages/CustomerDetail.vue')
  const { money } = moneyFunctionsOf('pages/CustomerDetail.vue')

  assert.match(source, /discountMoney\(use\.amount,\s*money\)/)
  assert.equal(format.discountMoney(2.55, money), '−CHF2.55')
})

test('the delivery band writes its edge and its charge with the function that keeps the centimes', () => {
  // data/deliveryOptions.js pulls in the admin caller, which node cannot load alone: the test reads its source.
  assert.match(sourceOf('data/deliveryOptions.js'), /:\s*money\(row\.shipping_amount\)/)
  assert.match(sourceOf('components/settings/ShippingRuleTable.vue'), /\{\{\s*money\(row\.shown_from\)\s*\}\}/)
})

test('an average is no total: 166.50 no longer reads CHF 166, its line is changed at build time', () => {
  const [path] = Object.keys(UPSTREAM_WORDS).filter((name) => name.endsWith('/Revenue.vue'))
  const missed = []
  const built = translateWords(sourceOf('pages/analytics/Revenue.vue'), UPSTREAM_WORDS[path], (from) => missed.push(from))

  assert.deepEqual(missed, [])
  assert.match(built, /label: __\('Avg\. order value'\), value: exactMoney\(/)
  assert.match(built, /import \{[^}]*\bexactMoney\b[^}]*\} from '..\/..\/data\/format'/)
  assert.equal(format.exactMoney(166.5), 'CHF166.50')
})

test('the totals of the home and the analytics stay in whole francs', () => {
  for (const file of [
    'components/home/StoreOverview.vue',
    'pages/analytics/Revenue.vue',
    'pages/analytics/Inventory.vue',
  ]) {
    const { money } = moneyFunctionsOf(file)

    assert.equal(money(277.9), 'CHF278', file)
  }
})
