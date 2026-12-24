//// Neoffice — added file (no upstream equivalent).
// The rules of the cash block, in centimes (design system readme §6.27, components/forms/cash-tender.contract.json).

export const NOTES = [1000, 2000, 5000, 10000, 20000, 100000]
export const COINS = [500, 200, 100, 50, 20, 10, 5]
// As on a till, with delete, the point and 0 in the fourth column.
export const PAD_KEYS = ['7', '8', '9', 'back', '4', '5', '6', '.', '1', '2', '3', '0']

const ROUND_STEPS = [1000, 5000, 10000, 20000]

export const toCents = (amount) => Math.round((Number(amount) || 0) * 100)

export const writeAmount = (cents) => (cents / 100).toFixed(2)

export const nameOfPiece = (cents) => (cents >= 100 ? String(cents / 100) : `${cents} ct`)

/** What goes back: the surplus, to the 5 centimes, never below zero. */
export function changeOf(received, due) {
  const surplus = received - due
  return surplus <= 0 ? 0 : Math.round(surplus / 5) * 5
}

/** The exact amount, then the next round ones above it; those that are a note only where no note can be tapped. */
export function quickAmounts(due, { withNotes = false } = {}) {
  const rounds = ROUND_STEPS.map((step) => Math.ceil(due / step) * step).filter(
    (cents) => cents > due && (withNotes || !NOTES.includes(cents)),
  )
  return [due, ...[...new Set(rounds)].slice(0, 3)]
}

/** « 50 + 2 × 20 »: what was tapped, the largest first; nothing for a single piece, which the field already says. */
export function writePieces(taps) {
  const kinds = Object.keys(taps).map(Number).sort((a, b) => b - a)
  if (kinds.reduce((sum, kind) => sum + taps[kind], 0) < 2) return ''
  return kinds.map((kind) => (taps[kind] > 1 ? `${taps[kind]} × ${nameOfPiece(kind)}` : nameOfPiece(kind))).join(' + ')
}

/** A figure typed by hand, its cents after a point or a comma. */
export function readAmount(text) {
  const amount = Number.parseFloat(String(text ?? '').replace(/[^\d.,]/g, '').replace(',', '.'))
  return Number.isFinite(amount) ? Math.round(amount * 100) : 0
}

/** The text of the field once a key of the pad is pressed: one point, two decimals at most. */
export function pressKey(text, key) {
  if (key === 'back') return text.slice(0, -1)
  if (key === '.') return text.includes('.') ? text : `${text || '0'}.`
  return /\.\d\d$/.test(text) ? text : text + key
}
