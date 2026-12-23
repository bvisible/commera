//// Neoffice — added file (no upstream equivalent): what a seller sets on a product beyond upstream's fields
// (commera.catalog.product_sheet), how each value is compared, copied into the page's draft and sent.

const text = (value) => value ?? ''
const flag = (value) => Boolean(value)
// null: the sizes differ, and no choice shows as made.
const choice = (value) => value ?? null
const days = (value) => (value === '' ? 0 : value == null ? null : Number(value))
const rows = (fields) => (value) =>
  (value ?? []).map((row) => Object.fromEntries(fields.map((field) => [field, row[field] ?? ''])))

export const SHEET_VALUES = {
  short_description: text,
  specifications: rows(['label', 'value']),
  tabs: rows(['title', 'content']),
  offers: rows(['title', 'subtitle', 'content']),
  recommended: rows(['product', 'title', 'image', 'price', 'is_published']),
  only_picked: flag,
  featured: flag,
  brand: text,
  price_on_request: choice,
  backorder: choice,
  lead_time_days: days,
  condition: choice,
}
export const SHEET_FIELDS = Object.keys(SHEET_VALUES)

const sent = (field, value) => (field === 'recommended' ? value.map((row) => row.product) : value)

export const sheetPayload = (draft, fields) =>
  Object.fromEntries(fields.map((field) => [field, sent(field, SHEET_VALUES[field](draft[field]))]))

// The fields of the sheet to send with a save. A first price takes the product off « on request » by itself: the choice shown
// on the page is sent with it, so it holds.
export function sheetFieldsToSave(changed, draft) {
  const fields = changed.filter((field) => field in SHEET_VALUES)
  const priced = changed.some((field) => field === 'price' || field === 'originalPrice')
  if (priced && draft.price_on_request && !fields.includes('price_on_request')) fields.push('price_on_request')
  return fields
}

// A key per row for the lists that are dragged: the row itself has no name of its own, and may be empty.
const keys = new WeakMap()
let lastKey = 0
export function rowKey(row) {
  if (!keys.has(row)) keys.set(row, (lastKey += 1))
  return keys.get(row)
}

export function movedRow(list, index, offset) {
  const to = index + offset
  if (to < 0 || to >= list.length) return list
  const next = [...list]
  next.splice(to, 0, ...next.splice(index, 1))
  return next
}

// The specifications copied from another product: a row already here keeps its value, unless it has none.
export function withCopiedSpecifications(own, copied) {
  const nameOf = (row) => row.label.trim().toLocaleLowerCase()
  const values = new Map(copied.map((row) => [nameOf(row), row.value]))
  const named = new Set(own.map(nameOf))
  return [
    ...own
      .filter((row) => row.label.trim() || row.value.trim())
      .map((row) => (row.value.trim() ? row : { ...row, value: values.get(nameOf(row)) ?? '' })),
    ...copied.filter((row) => !named.has(nameOf(row))).map((row) => ({ ...row })),
  ]
}

// The first words of a tab, for its line in the list.
export function excerpt(content, length = 60) {
  const words = String(content ?? '')
    .replace(/<[^>]*>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/\s+/g, ' ')
    .trim()
  return words.length > length ? `${words.slice(0, length).trimEnd()}…` : words
}
