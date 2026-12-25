//// Neoffice — added file (no upstream equivalent). Terms such as « 2 % at 10 days »: what the server offers
//// (orders/early_discount.py), said in the windows that write down a payment.
import { shortDate } from '../../data/format.js'
import { __ } from '../../data/translation.js'
import { orderDueAmount } from './fulfilmentView.js'

/** What stays due once `amount` is written down: nothing when it is all that is due less the discount.
 *  `due`: read since the page was, for a window that asks the server again; the offer is worth what it was made on. */
export function leftAfter(order, amount, due = orderDueAmount(order)) {
  const offer = order.early_discount
  return amount === offer?.amount && !offer.refused && due === orderDueAmount(order) ? 0 : due - amount
}

/** The line under the amount, read to the cent as the server does. */
export function collectionHint(order, typed, money) {
  const amount = Math.round(Number(typed) * 100) / 100
  if (amount === order.early_discount?.amount) {
    if (order.early_discount.refused) return order.early_discount.refused
    return __('Collect {0} now · the discount of {1} settles the rest', [money(amount), money(order.early_discount.discount)])
  }
  return __('Collect {0} now · {1} left', [money(amount), money(leftAfter(order, amount))])
}

/** The two amounts a buyer may have sent while the discount runs, the whole one first; none once it is over. One the
 *  books cannot take says why, and is not picked. */
export function amountChoices(order) {
  const offer = order.early_discount
  if (!offer) return []
  const name = offer.percent
    ? __('With the discount of {0}%', [offer.percent], 'Early payment')
    : __('With the discount', null, 'Early payment')
  const until = shortDate(offer.until) // apart: a call among the values hides the context from the catalogue
  return [
    { amount: orderDueAmount(order), name: __('The whole amount', null, 'Early payment'), until: '' },
    { amount: offer.amount, name, until: offer.refused || __('until {0}', [until], 'Early payment'), refused: Boolean(offer.refused) },
  ]
}
