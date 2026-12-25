//// Neoffice — added file (no upstream equivalent)
import { areAllClosed, describeClosing } from './closure.js'
import { count } from './format.js'
import { language } from './boot.js'
import { __ } from './translation.js'

// What the products lack to be found on Google (design board 35).
export function buildGoogleTask({ total, ready }) {
  const left = total - ready
  return {
    key: 'google',
    title: __('Be found on Google'),
    description:
      left === 1
        ? __('{0} products out of {1} are ready. The last one lacks a text, a photo or a title of its own.', [count(ready), count(total)])
        : __('{0} products out of {1} are ready. The other {2} lack a text, a photo or a title of their own.', [count(ready), count(total), count(left)]),
    action: left === 1 ? __('See the product') : __('See the {0} products', [count(left)]),
    done: !left,
  }
}

// What the former shop took and this one does not yet: brought over switched off, for want of a choice only the merchant makes.
export function buildOldPaymentsTask(names) {
  return {
    key: 'old_payments',
    title: __('Complete your payment methods'),
    description: __('Your former shop also took {0}. Buyers cannot pay this way until you complete it.', [
      new Intl.ListFormat([language, 'en'], { type: 'conjunction' }).format(names),
    ]),
    action: __('Open payments'),
    route: '/settings/payments',
    done: false,
  }
}

// A published store is open or closed (design board 10).
export const describeShop = (closure) => {
  const { closed } = closure
  const closedWords = areAllClosed(closure) ? __('Your shops are closed') : __('Your shop is closed')
  return {
    dot: null,
    label: null,
    headline: closed ? closedWords : __('Your shop is open'),
    subline: closed ? describeClosing(closed) : __('Anyone with your store link can browse products and place orders.'),
  }
}
