//// Neoffice — added file (no upstream equivalent). What a buyer's return request says to the store (ReturnRequestCard.vue).
import { shortDate, statusTheme } from '../../data/format.js'
import { erpnextLink } from '../../data/erpnext.js'
import { __ } from '../../data/translation.js'

export const headlineOf = (request) =>
  request.status === 'accepted' ? __('Return of {0}: accepted', [request.person]) : __('{0} asks for a return', [request.person])

// The badge of the order's head: a request to answer comes before one to receive.
export function badgeOf(requests) {
  if (!requests?.length) return null
  const waits = requests.some((request) => request.status === 'requested')
  return waits
    ? { label: __('Return requested'), theme: statusTheme('return_requested') }
    : { label: __('Return accepted'), theme: statusTheme('return_accepted') }
}

// A short date may end with a dot of its own (« 23 déc. »): the sentence keeps one.
const oneDot = (sentence) => sentence.replaceAll('..', '.')

export const deliveryLine = (request) => oneDot(sayWhere(request))

function sayWhere(request) {
  if (request.status === 'accepted') {
    return request.answered_by
      ? __('Accepted by {0} on {1}. The goods are still to come.', [request.answered_by, shortDate(request.answered_on)])
      : __('The goods are still to come.')
  }
  return [
    request.delivered_on && __('Delivered on {0}.', [shortDate(request.delivered_on)]),
    request.last_return_date && __('Return possible until {0}.', [shortDate(request.last_return_date)]),
  ]
    .filter(Boolean)
    .join(' ')
}

// The ERP's own window receives the goods and gives the money back; it comes back to `back` when it closes.
export function receiveUrl(request, back) {
  const params = new URLSearchParams({ customer_return: request.name, back })
  return `${erpnextLink('Delivery Note', request.delivery_note)}?${params}`
}
