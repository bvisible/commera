//// Neoffice — added file (no upstream equivalent)
import { count } from './format.js'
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

// A published store on a website that is offline or closed is not live: visitors do not reach it.
export const describeClosedSite = (siteState) => {
  if (siteState === 'offline') {
    return {
      dot: null,
      label: null,
      headline: __('Your shop is offline'),
      subline: __('Your store is published, but its address leads visitors to a sign-in page. Put the shop online to open it.'),
    }
  }
  return {
    dot: null,
    label: null,
    headline: __('Your shop is closed for maintenance'),
    subline: __('Visitors see the closed page of your shop and cannot place orders. Open it again in Settings, Shops.'),
  }
}
