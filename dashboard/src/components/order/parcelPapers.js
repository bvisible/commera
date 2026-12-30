//// Neoffice — added file (no upstream equivalent). The words and the addresses of the papers of a parcel (returnSheet.js).
import { __ } from '../../data/translation.js'
import { orderRoute } from '../../ia/routes.js'

// Beyond these lines a packing slip may take a second page: the menu no longer counts them.
const LINES_ON_A_PAGE = 8
const PAGES = { both: 2, slip: 1, sheet: 1 }
const NAMES = {
  both: __('Packing slip and return sheet'),
  slip: __('Packing slip alone'),
  sheet: __('Return sheet alone'),
}

export const papersOf = (lines) =>
  Object.keys(NAMES).map((papers) => ({
    papers,
    label: NAMES[papers],
    pages: papers !== 'sheet' && lines > LINES_ON_A_PAGE ? '' : PAGES[papers] === 1 ? __('1 page') : __('{0} pages', [PAGES[papers]]),
  }))

export const papersUrl = (parcels, papers) =>
  `/api/method/commera.api.admin.return_sheets.print_papers?${new URLSearchParams({ delivery_notes: JSON.stringify(parcels), papers })}`

export const labelText = (label) => (label.paid_by === 'shop' ? __('Return label paid by you') : __('Return label paid by the customer'))

/** The eighteen digits of a parcel, scanned or typed with their dots; else nothing. */
export function readParcelNumber(typed) {
  const digits = String(typed ?? '').replace(/[.\s]/g, '')
  return /^\d{18}$/.test(digits) ? digits : ''
}

/** Where a row of a search leads: found by a return label, the order opens on the parcel that bears it. */
export function foundOrderRoute(name, searched) {
  const parcel = readParcelNumber(searched)
  return parcel ? `${orderRoute(name)}?parcel=${parcel}` : orderRoute(name)
}
