//// Neoffice — added file (no upstream equivalent). What the returns settings say and accept (ReturnSettings.vue, ReturnSheet.vue).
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

// ---- The sheet slipped into each parcel ----

export const SHEET_PAPERS = [
  { value: 'peel_off', label: __('Peel-off label', null, 'The paper of the return sheet') },
  { value: 'plain', label: __('Plain paper') },
]
const SHEET_LABELS = {
  customer: __('Paid by the customer', null, 'Return label'),
  shop: __('Paid by you', null, 'Return label'),
  none: __('Your address alone', null, 'Return label'),
}
/** The labels the sheet can bear: those chosen above, and none. */
export const sheetLabels = ({ labels }) => [...labels, 'none'].map((value) => ({ value, label: SHEET_LABELS[value] }))

export function sheetLabelNote({ sheet, label, reasons }) {
  if (sheet.label === 'shop') return __('Every return is free for the customer, whatever the reason.')
  if (sheet.label === 'customer' && reasons.length && reasons.every((row) => row.paid_by === 'shop')) {
    return __('You pay the postage for every reason: the sheet bears your address, without a label to pay.')
  }
  if (sheet.label === 'customer') {
    return label.kind === 'none'
      ? __('For a damaged item, the customer pays the postage and you pay it back.')
      : __('A damaged item stays free: the customer receives the other label online.')
  }
  return sheet.labels.length
    ? __('The customer cuts out your address and sticks it on the parcel.')
    : __('Choose a return label above to print it here.')
}

export const changeTip = (tips, index, patch) => tips.map((tip, place) => (place === index ? { ...tip, ...patch } : tip))

export const sheetUrl = (isTrial) => `/api/method/commera.api.admin.return_sheets.preview_sheet?trial=${isTrial ? 1 : 0}`

export const isPdf = (file) => file.type === 'application/pdf' || /\.pdf$/i.test(file.name)

export function saveAnswerFor(patch) {
  if ('reasons' in patch) return __('Reasons saved')
  if ('accepts' in patch) return patch.accepts ? __('Your customers can ask for a return') : __('Online returns are off')
  if ('days' in patch) return __('Time to return saved')
  if ('label_kind' in patch || 'buyer_label_kind' in patch) return __('Return label saved')
  if ('sheet' in patch) return __('Return sheet saved')
  return __('Saved')
}
