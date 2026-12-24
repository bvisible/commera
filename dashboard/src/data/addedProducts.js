//// Neoffice — added file (no upstream equivalent).
// The words of « Add product » once items were taken from Neoffice, and whether one product was added or several.
import { __ } from './translation.js'

export const itemsLeftLabel = (count) => (count === 1 ? __('1 item not in the shop yet') : __('{0} items not in the shop yet', [count]))

export function takeLabel(ticked) {
  if (!ticked) return __('Add to the shop')
  return ticked === 1 ? __('Add 1 product') : __('Add {0} products', [ticked])
}

/** The one product to open when a single item was taken and nothing needs saying about it, else null: the summary is shown. */
export function soleProduct(status, taken) {
  const isPlain = status?.created === 1 && taken.length === 1 && !status.failed?.length && !status.folded?.length
  return isPlain ? taken[0] : null
}

export const isWaiting = (product) => !product.is_online && !product.is_ready

export function addedTitle(created, published) {
  if (published === 0) return __('No product went online')
  if (published != null) return published === 1 ? __('1 product is online') : __('{0} products are online', [published])
  if (!created) return __('No product was added')
  return created === 1 ? __('1 product added, not online yet') : __('{0} products added, not online yet', [created])
}

export function addedBody(products) {
  const ready = products.filter((product) => product.is_ready).length
  const unpriced = products.filter((product) => isWaiting(product) && product.needs_price).length
  const parts = []
  if (ready) parts.push(ready === 1 ? __('1 is ready.') : __('{0} are ready.', [ready]))
  if (unpriced) parts.push(unpriced === 1 ? __('1 needs a price.') : __('{0} need a price.', [unpriced]))
  return parts.join(' ')
}

export const putOnlineLabel = (ready) => (ready === 1 ? __('Put online the one that is ready') : __('Put online the {0} that are ready', [ready]))

export function stateOf(product) {
  if (product.is_online) return { label: __('Online', null, 'A product of the shop'), tone: 'success' }
  if (product.is_ready) return { label: __('Ready', null, 'A product of the shop'), tone: 'success' }
  return { label: product.needs_price ? __('No price') : __('To complete', null, 'A product of the shop'), tone: 'warn' }
}
