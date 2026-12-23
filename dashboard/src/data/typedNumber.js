// //// Neoffice — added file (no upstream equivalent). A number as a person types it, in the number format of any site.

// 1,500 · 1,500.00 · 1,23,456.00, and 1.500 · 1.500,00.
const GROUPED = /^[1-9]\d{0,2}(?:,\d{2,3})*,\d{3}(?:\.\d+)?$|^[1-9]\d{0,2}(?:\.\d{3})+(?:,\d+)?$/

// 1'500.00, 1 500,00, 1.500,00 and 1500 are the same amount. NaN for what is no number, and for what reads two ways: 1.500
// is 1500 where the point sets the thousands apart (`group`), and nothing sure elsewhere.
export function readNumber(typed, { group = '', decimals = 2 } = {}) {
  let text = String(typed ?? '').replace(/[\s'’\u00a0\u202f]/g, '')
  const [first, second] = text.match(/[.,]/g) ?? []
  if (GROUPED.test(text) && (second || first === group)) text = text.replaceAll(first, '')
  text = text.replace(',', '.')
  if (!/^\d+(\.\d+)?$/.test(text)) return NaN
  return (text.split('.')[1] ?? '').length > decimals ? NaN : Number(text)
}

// The marks of a format, read off what it writes: { group: ',', decimal: '.' }.
export function readMarks(write) {
  const group = write(1000, 0).replace(/\d/g, '')
  return { group, decimal: write(1.5, 1).replace(/\d/g, '') || (group === '.' ? ',' : '.') }
}
