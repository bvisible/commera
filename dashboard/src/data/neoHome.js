//// Neoffice — added file (no upstream equivalent)
import { areAllClosed, describeClosing } from './closure.js'
import { count } from './format.js'
import { isLeftBehindOpen, titleLeftBehind } from './leftBehind.js'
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

// What the takeover of the former shop left to do, or did not bring over: the first point in full, the others in the window.
export function buildLeftBehindTask(lines) {
  const [first] = [...lines].sort((one, other) => other.to_do - one.to_do)
  const others = lines.length - 1
  const more = others === 1 ? __('There is one more point.') : __('There are {0} more points.', [count(others)])
  return {
    key: 'left_behind',
    title: titleLeftBehind(lines),
    description: others ? `${first.text} ${more}` : first.text,
    action: __('See the list'),
    onAction: () => (isLeftBehindOpen.value = true),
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
