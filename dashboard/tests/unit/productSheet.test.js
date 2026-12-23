//// Neoffice — added file (no upstream equivalent): what the product page adds to upstream's fields, compared, saved and copied.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { changedFields, rebaseDraft, storedDraft } from '../../src/data/productDraft.js'
import {
  SHEET_FIELDS,
  excerpt,
  googleDefaults,
  isBarcode,
  isDelay,
  isWebAddress,
  movedRow,
  rowKey,
  sheetFieldsToSave,
  sheetPayload,
  withCopiedSpecifications,
} from '../../src/data/productSheet.js'

const server = (overrides = {}) => ({
  short_description: 'Solid oak',
  specifications: [{ label: 'Wood', value: 'Oak' }],
  tabs: [{ title: 'Care', content: '<p>Dry</p>' }],
  offers: [],
  recommended: [{ product: 'CUP', title: 'Cup', image: null, price: 8, is_published: true }],
  only_picked: false,
  featured: false,
  brand: '',
  price_on_request: false,
  backorder: null,
  lead_time_days: null,
  condition: 'New',
  ...overrides,
})
const stored = (overrides) => storedDraft(server(overrides), SHEET_FIELDS)

test('a sheet just read has nothing to save', () => {
  assert.deepEqual(changedFields(stored(), stored()), [])
})

test('typing in a row of the draft leaves the stored one alone', () => {
  const base = stored()
  const draft = storedDraft(base, SHEET_FIELDS)
  draft.specifications[0].value = 'Walnut'
  assert.equal(base.specifications[0].value, 'Oak')
  assert.deepEqual(changedFields(draft, base), ['specifications'])
})

test('the order of the rows is a change', () => {
  const rows = [{ label: 'Wood', value: 'Oak' }, { label: 'Height', value: '90 cm' }]
  const base = stored({ specifications: rows })
  const draft = { ...storedDraft(base, SHEET_FIELDS), specifications: movedRow(base.specifications, 1, -1) }
  assert.deepEqual(draft.specifications.map((row) => row.label), ['Height', 'Wood'])
  assert.deepEqual(changedFields(draft, base), ['specifications'])
})

test('sizes that differ show no choice, and « no » is a choice then', () => {
  const base = stored()
  assert.equal(base.backorder, null)
  assert.deepEqual(changedFields({ ...base, backorder: false }, base), ['backorder'])
  assert.deepEqual(sheetPayload({ ...base, backorder: false }, ['backorder']), { backorder: false })
})

test('a delay typed as text is a number, an emptied one is zero', () => {
  const base = stored({ lead_time_days: 10 })
  assert.deepEqual(changedFields({ ...base, lead_time_days: '10' }, base), [])
  assert.deepEqual(sheetPayload({ ...base, lead_time_days: '' }, ['lead_time_days']), { lead_time_days: 0 })
})

test('the picks are sent by their product', () => {
  assert.deepEqual(sheetPayload(stored(), ['recommended']), { recommended: ['CUP'] })
})

test('a price typed on a product on request keeps it on request', () => {
  const draft = stored({ price_on_request: true })
  assert.deepEqual(sheetFieldsToSave(['price', 'title'], draft), ['price_on_request'])
  assert.deepEqual(sheetFieldsToSave(['price'], stored()), [])
  assert.deepEqual(sheetFieldsToSave(['price', 'price_on_request'], draft), ['price_on_request'])
})

test('a reload keeps the row being written and follows the rest', () => {
  const previous = stored()
  const draft = { ...storedDraft(previous, SHEET_FIELDS), specifications: [{ label: 'Wood', value: 'Ash' }] }
  const rebased = rebaseDraft(draft, previous, stored({ short_description: 'From the ERP' }))
  assert.equal(rebased.short_description, 'From the ERP')
  assert.equal(rebased.specifications[0].value, 'Ash')
})

test('copied specifications fill what is empty and never replace', () => {
  const own = [{ label: 'Wood', value: 'Oak' }, { label: 'height', value: '' }, { label: '', value: '' }]
  const copied = [{ label: 'Wood', value: 'Pine' }, { label: 'Height', value: '90 cm' }, { label: 'Care', value: 'Dry' }]
  assert.deepEqual(withCopiedSpecifications(own, copied), [
    { label: 'Wood', value: 'Oak' },
    { label: 'height', value: '90 cm' },
    { label: 'Care', value: 'Dry' },
  ])
})

test('a row keeps its key when it moves, and two empty rows have two', () => {
  const [first, second] = [{ label: '' }, { label: '' }]
  const key = rowKey(first)
  assert.notEqual(key, rowKey(second))
  assert.equal(rowKey(movedRow([first, second], 0, 1)[1]), key)
})

test('a row at the end does not move further', () => {
  const rows = [{ label: 'a' }, { label: 'b' }]
  assert.equal(movedRow(rows, 0, -1), rows)
  assert.equal(movedRow(rows, 1, 1), rows)
})

test('the line of a tab shows its first words, without its layout', () => {
  assert.equal(excerpt('<p>Rinse &amp; dry</p><p>By hand.</p>'), 'Rinse & dry By hand.')
  assert.equal(excerpt('abcdef', 3), 'abc…')
})

test('Google shows the product where a page has no text of its own', () => {
  assert.deepEqual(googleDefaults({ title: ' Carafe ', description: '<p>Blown &amp; made by hand.</p>', store: 'Maison' }), {
    title: 'Carafe | Maison',
    description: 'Blown & made by hand.',
  })
  assert.deepEqual(googleDefaults({ title: 'Carafe', description: '<p></p>', store: '' }), { title: 'Carafe', description: 'Carafe' })
  assert.ok(googleDefaults({ title: 'C', description: 'word '.repeat(80), store: '' }).description.length <= 160)
})

test('a barcode is a number whose last digit checks the others', () => {
  for (const code of ['4006381333931', '96385074', '036000291452', '10614141000415']) assert.ok(isBarcode(code), code)
  for (const code of ['4006381333932', '400638133393', '40063813339310', 'SHELF-12', '']) assert.ok(!isBarcode(code), code)
})

test('a video on the web has a full address', () => {
  assert.deepEqual(['https://youtu.be/x', ' HTTP://a.ch/b ', 'pas une adresse', 'javascript:alert(1)', 'https://'].map(isWebAddress), [true, true, false, false, false])
})

test('an announced delay is a whole number of days, a year at most; none is a delay of zero', () => {
  assert.deepEqual([null, '', 0, '5', 365].map(isDelay), [true, true, true, true, true])
  assert.deepEqual([-5, 366, 2.5, 'x'].map(isDelay), [false, false, false, false])
})
