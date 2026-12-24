//// Neoffice — added file (no upstream equivalent): what Home says while the former shop's products are not here yet
//// (webshop_catalog/takeover.py get_state).
import { describeClosing } from './closure.js'
import { count } from './format.js'
import { __ } from './translation.js'

const says = (headline, subline) => ({ dot: null, label: null, headline, subline })

export function describeTakeover({ products, status, old_shop_serves: isServing }, { closed } = {}) {
  if (status === 'running') {
    return says(__('Your shop is being brought over'), __('This takes a few minutes. You can leave this page.'))
  }
  if (status === 'failed') {
    return says(__('Your shop was not brought over'), __('Visitors see no change. Try again, and contact support if it stops again.'))
  }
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
