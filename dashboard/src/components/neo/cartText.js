//// Neoffice — added file (no upstream equivalent).
// A cart in words: the same in the report and in the list of the carts nobody ordered (api/admin/neo_carts.py).
import { count, shortDate } from '../../data/format.js'
import { __ } from '../../data/translation.js'

/** « 12 × Glass, Carafe and 2 more »: the first articles, and how many others the cart holds. */
export function contentsOf({ items, more }) {
  const named = items.map(({ title, qty }) => (qty > 1 ? `${count(qty)} × ${title}` : title)).join(', ')
  if (!more) return named
  return more === 1 ? __('{0} and 1 more', [named]) : __('{0} and {1} more', [named, count(more)])
}

/** Whether its shopper was reminded. A cart that never reached the checkout has nobody to write to. */
export function reminderText({ state, sent_on: sentOn, checkout }) {
  if (!checkout) return ''
  if (state === 'Sent') {
    const day = shortDate(sentOn)
    return __('Sent on {0}', [day], 'The reminder of a cart')
  }
  return state === 'Scheduled' ? __('About to leave', null, 'The reminder of a cart') : __('Not sent', null, 'The reminder of a cart')
}

/** Why the reminder cannot leave from here, in a sentence. Nothing when it can. */
export function whyNoReminder({ state, checkout, can_send: canSend, shop_closed: isClosed }) {
  if (canSend) return ''
  if (!checkout) return __('This shopper never reached the checkout: there is no address to write to.')
  if (state === 'Sent') return __('They were reminded already.')
  if (state === 'Scheduled') return __('The reminder leaves by itself.')
  return isClosed ? __('Its shop is closed: open it before you write.') : __('They are still at the checkout.')
}
