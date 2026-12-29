//// Neoffice — added file (no upstream equivalent): what Home says while the former shop's products are not here yet
//// (webshop_catalog/takeover.py get_state).
import { describeClosing } from './closure.js'
import { count } from './format.js'
import { __ } from './translation.js'

// Measured on a server of a client's size: 6 349 articles online in 24 min 20 s.
const ARTICLES_A_MINUTE = 255

// Counted by five minutes, upwards: the merchant plans the day with it.
export function sayDuration(articles) {
  const minutes = Math.ceil((articles || 0) / ARTICLES_A_MINUTE / 5) * 5
  return minutes > 5 ? __('This takes about {0} minutes.', [minutes]) : __('This takes a few minutes.')
}

const says = (headline, subline) => ({ dot: null, label: null, headline, subline })

// The website to answer for first: said offline while the former shop still sells on it (closure.get_shops_sold_offline).
export const siteToAnswerFor = ({ status, sold_offline: sites = [] }) => (status === 'running' ? null : (sites[0] ?? null))

// What stopped it, kept until the next try: the server, or the products it would have opened without.
function sayWhatStopped({ busy, count: missing }) {
  if (busy) return __('The server was too busy to finish. Visitors see no change. Try again later.')
  if (!missing) return __('Visitors see no change. Try again, and contact support if it stops again.')
  if (missing === 1) {
    return __('A product could not come over. Visitors see no change. Correct it, or take it offline in the former shop, then try again.')
  }
  return __('{0} products could not come over. Visitors see no change. Correct them, or take them offline in the former shop, then try again.', [
    count(missing),
  ])
}

export function describeTakeover(
  { products, status, stopped, old_shop_serves: isServing, sold_offline: sites = [] },
  { closed } = {},
) {
  if (status === 'running') {
    return says(__('Your shop is being brought over'), `${sayDuration(products)} ${__('You can leave this page.')}`)
  }
  const site = siteToAnswerFor({ status, sold_offline: sites })
  if (site) {
    return says(
      __('Your website is offline and your former shop still sells'),
      __('Put {0} online, or close the shop. You can then bring your shop over.', [site.title]),
    )
  }
  if (status === 'failed') return says(__('Your shop was not brought over'), sayWhatStopped(stopped ?? {}))
  const missing =
    products === 1
      ? __('Its product is not in the new shop yet.')
      : __('Its {0} products are not in the new shop yet.', [count(products)])
  if (isServing && closed) return says(__('Your former shop is closed'), `${missing} ${describeClosing(closed)}`)
  return says(
    isServing ? __('Your former shop is still open') : __('Your former shop has not been brought over'),
    `${missing} ${isServing ? __('Visitors still see the former shop.') : __('Visitors see a closed page.')}`,
  )
}
