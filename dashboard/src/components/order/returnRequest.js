//// Neoffice — added file (no upstream equivalent). What a buyer's return request says to the store (ReturnRequestCard.vue).
import { count, shortDate, statusTheme } from '../../data/format.js'
import { erpnextLink } from '../../data/erpnext.js'
import { __ } from '../../data/translation.js'
import { receivedText } from '../neo/accountRequest.js'

export const isExchange = (request) => request.wish === 'exchange'
export const isBack = (request) => request.status === 'received'
const leavesAtOnce = (request) => request.exchange_leaves === 'at_once'

export function headlineOf(request) {
  const isAccepted = request.status === 'accepted'
  if (!isExchange(request)) return isAccepted ? __('Return of {0}: accepted', [request.person]) : __('{0} asks for a return', [request.person])
  if (isBack(request)) return __('Exchange: the item is back')
  return isAccepted ? __('Exchange of {0}: accepted', [request.person]) : __('{0} asks for an exchange', [request.person])
}

export const whenOf = (request) =>
  receivedText(isBack(request) ? request.steps?.find((step) => step.key === 'back')?.on : request.asked_on)

/** The new item has its order and its parcel has not left, though nothing holds it any more. */
export const isToSend = (request) =>
  isExchange(request) &&
  Boolean(request.exchange && !request.exchange.shipped_on) &&
  (isBack(request) || (request.status === 'accepted' && leavesAtOnce(request)))

/** An accepted exchange given up for the money: no credit note has paid for its new item, which is still here, or left before
 *  the first one was back. */
export const canRefundInstead = (request) =>
  isExchange(request) &&
  !request.exchange?.is_settled &&
  (isBack(request) || (request.status === 'accepted' && !request.exchange?.shipped_on))

/** The new item has left: the exchange can only be closed, and whoever has the item owes it. */
export const neverCameBack = (request) =>
  isExchange(request) && request.status === 'accepted' && Boolean(request.exchange?.shipped_on)

/** What a new item that has left without the first one becomes. */
export const owedText = (request) => __('The new item has left and its buyer now owes it: write its invoice from order {0}.', [request.exchange.order])

export function refundInsteadText(request) {
  if (request.exchange?.shipped_on) return owedText(request)
  if (isBack(request)) return __('The new item goes back on sale. The first one is back: the buyer is still to be refunded.')
  return request.exchange
    ? __('The new item goes back on sale, and the buyer is refunded once the first one is back.')
    : __('The buyer is refunded once the first one is back.')
}

// First the answers the store owes, then the parcels, then the goods it waits for.
const STATES = {
  exchange_requested: __('Exchange requested'),
  return_requested: __('Return requested'),
  exchange_to_send: __('Exchange to send'),
  exchange_accepted: __('Exchange accepted'),
  return_accepted: __('Return accepted'),
  parcel_back: __('Parcel back'),
}
const stateOf = (request) =>
  isBack(request) ? 'exchange_to_send' : `${isExchange(request) ? 'exchange' : 'return'}_${request.status}`

/** The badge of the order's head: the list says the same (store_returns.describe_state). `parcels`: come back without a word. */
export function badgeOf(requests, parcels) {
  const states = [...(requests ?? []).map(stateOf), ...(parcels?.length ? ['parcel_back'] : [])]
  const key = Object.keys(STATES).find((state) => states.includes(state))
  return key ? { label: STATES[key], theme: statusTheme(key) } : null
}

// ---- An exchange: what replaces what ----

export const newItemOf = (line) => (line.exchange.is_same ? __('The same one, new') : line.exchange.to_label)

/** The new item can no longer be promised. A line without a number sells without counting its stock. */
export const isSoldOut = (request) =>
  isExchange(request) &&
  request.status === 'requested' &&
  (!request.can_exchange || request.lines.some(({ qty, exchange }) => exchange && exchange.stock !== null && exchange.stock < qty))

const stockText = (stock) => (stock > 0 ? __('{0} in stock', [count(stock)]) : __('Sold out', null, 'An item'))

export function exchangeNote(request, line) {
  const { order, is_reserved: isReserved } = request.exchange ?? {}
  const parts = isBack(request)
    ? [__('Order {0}, nothing to pay', [order]), isReserved && __('reserved', null, 'An order')]
    : [
        line.qty > 1 && `× ${count(line.qty)}`,
        line.reason && __('Reason: {0}', [line.reason]),
        request.status === 'requested' && line.exchange.stock !== null && stockText(line.exchange.stock),
      ]
  return parts.filter(Boolean).join(' · ')
}

export function reserveText(request) {
  if (!isExchange(request)) return ''
  const { exchange } = request
  if (request.status === 'requested') {
    if (isSoldOut(request)) return __('The new item is sold out. Offer a refund instead.')
    return leavesAtOnce(request)
      ? __('The new item is reserved as soon as you accept, and can leave at once.')
      : __('The new item is reserved as soon as you accept. It leaves once the first one is back.')
  }
  if (!exchange) return __('The order of the new item was cancelled: nothing is reserved.')
  if (exchange.shipped_on) return oneDot(__('The new item left on {0}.', [shortDate(exchange.shipped_on)]))
  if (!exchange.is_reserved) return __('The new item is not reserved: there is not enough stock.')
  return leavesAtOnce(request) ? __('The new item is reserved. It can leave now.') : __('The new item is reserved. It leaves once the first one is back.')
}

// ---- The way back: which paper, and who pays ----

const PAPERS = {
  shop: {
    swiss_post: (person) => __('{0} receives the Swiss Post label.', [person]),
    own: (person) => __('{0} receives your label.', [person]),
    none: (person) => __('{0} receives a slip, pays the postage and keeps the receipt: pay it back with the item.', [person]),
  },
  customer: {
    swiss_post: (person) => __('{0} receives a Swiss Post label to pay at the counter.', [person]),
    none: (person) => __('{0} receives the address and a slip to put in the parcel.', [person]),
  },
}

export const paperOf = (request) => ({
  text: (PAPERS[request.paid_by][request.label_kind] ?? PAPERS[request.paid_by].none)(request.person),
  payer: request.paid_by === 'shop' ? __('Return paid by you.') : __('Return paid by the customer.'),
})

// ---- The dates ----

const STEPS = {
  asked: __('Requested', null, 'Return'),
  accepted: __('Accepted', null, 'Return'),
  back: __('Back', null, 'Return'),
  sent: __('Sent', null, 'Return'),
}
export const stepsOf = (request) =>
  request.steps.map(({ key, on, note }) => ({ key, label: STEPS[key], isDone: Boolean(on), note: note || (on ? shortDate(on) : '') }))

// A short date may end with a dot of its own (« 23 déc. »): the sentence keeps one.
const oneDot = (sentence) => sentence.replaceAll('..', '.')

export const deliveryLine = (request) => oneDot(sayWhere(request))

function sayWhere(request) {
  if (isBack(request)) {
    return request.exchange?.is_settled
      ? __('Credit note and new invoice made, one settled by the other.')
      : __('The credit note and the new invoice are still to be settled.')
  }
  const parts =
    request.status === 'accepted'
      ? [
          request.answered_by
            ? __('Accepted by {0} on {1}. The goods are still to come.', [request.answered_by, shortDate(request.answered_on)])
            : __('The goods are still to come.'),
          request.send_back_by && __('To be sent back by {0}.', [shortDate(request.send_back_by)]),
        ]
      : [
          request.delivered_on
            ? __('Delivered on {0}.', [shortDate(request.delivered_on)])
            : request.status === 'requested' && __('This parcel is not marked as delivered yet.'),
          request.last_return_date && __('Return possible until {0}.', [shortDate(request.last_return_date)]),
        ]
  return parts.filter(Boolean).join(' ')
}

// ---- The store's answer (ReturnAnswerDialog.vue) ----

export const eyebrowOf = ({ person, lines }) =>
  [person, lines.length === 1 ? lines[0].title : __('{0} items', [count(lines.length)], 'Return')].join(' · ')

export const acceptText = (wish) => (wish === 'exchange' ? __('Accept the exchange') : __('Accept the return'))
export const refuseText = (wish) => (wish === 'exchange' ? __('Refuse the exchange') : __('Refuse the return'))

/** What the button of the window does, by the wish chosen in it. */
export function actionOf(request, wish, refuses) {
  if (refuses) return neverCameBack(request) ? __('Close the exchange') : refuseText(request.wish)
  return canRefundInstead(request) ? __('Refund instead') : acceptText(wish)
}

export const offersOf = (request) =>
  request.status === 'requested' && request.can_exchange && !isSoldOut(request) ? ['exchange', 'refund'] : ['refund']

/** The answer the window shows: what was `chosen` in it, else what the buyer asked, within what the store can do. */
export function draftAnswer(request, chosen = {}) {
  const offers = offersOf(request)
  const wish = chosen.wish ?? request.wish
  const payer = chosen.paid_by ?? request.paid_by
  const label = chosen.label_kind ?? (request.paid_by === 'shop' ? request.label_kind : null)
  return {
    wish: offers.includes(wish) ? wish : offers[0],
    paid_by: payer,
    label_kind: request.label_choices.includes(label) ? label : request.label_choices[0],
    word: chosen.word ?? '',
  }
}

/** The label is chosen when the shop pays. A customer who pays gets the one of the settings: none is named. */
export function answerOf({ label_kind: kind, word, ...chosen }) {
  return { accepted: 1, ...chosen, ...(chosen.paid_by === 'shop' ? { label_kind: kind } : {}), word: word.trim() }
}

// The ERP's own window receives the goods and gives the money back; it comes back to `back` when it closes.
export function receiveUrl(request, back) {
  const params = new URLSearchParams({ customer_return: request.name, back })
  return `${erpnextLink('Delivery Note', request.delivery_note)}?${params}`
}
