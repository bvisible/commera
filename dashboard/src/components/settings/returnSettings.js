//// Neoffice — added file (no upstream equivalent). What the returns settings say and accept (ReturnSettings.vue).
import { __ } from '../../data/translation.js'

export const OFFERS = [
  { value: 'both', label: __('Exchange or refund') },
  { value: 'exchange', label: __('Exchange', null, 'Return') },
  { value: 'refund', label: __('Refund', null, 'Return') },
]
export const PAYERS = [
  { value: 'shop', label: __('The shop') },
  { value: 'customer', label: __('The customer', null, 'Return') },
]
export const LEAVES = [
  { value: 'after', label: __('Once the first one is back') },
  { value: 'at_once', label: __('At once', null, 'When an exchanged item leaves') },
]

const tidy = (typed) => String(typed ?? '').trim().replace(/\s+/g, ' ')
export const isKnown = (reasons, typed) =>
  reasons.some((row) => row.label.toLocaleLowerCase() === tidy(typed).toLocaleLowerCase())

/** The list with the new reason, or null when it says nothing new. The way back it opens costs the shop nothing until it says so. */
export function addReason(reasons, typed) {
  const label = tidy(typed)
  return label && !isKnown(reasons, label) ? [...reasons, { label, offers: 'both', paid_by: 'customer' }] : null
}

export const changeReason = (reasons, index, patch) => reasons.map((row, place) => (place === index ? { ...row, ...patch } : row))
export const removeReason = (reasons, index) => reasons.filter((_row, place) => place !== index)

export const isPdf = (file) => file.type === 'application/pdf' || /\.pdf$/i.test(file.name)

export function saveAnswerFor(patch) {
  if ('reasons' in patch) return __('Reasons saved')
  if ('accepts' in patch) return patch.accepts ? __('Your customers can ask for a return') : __('Online returns are off')
  if ('days' in patch) return __('Time to return saved')
  if ('label_kind' in patch) return __('Return label saved')
  return __('Saved')
}
