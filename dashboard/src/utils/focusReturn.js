//// Neoffice — added file (no upstream equivalent): a window opened by our own `open`, with no reka trigger, gives the focus
//// back to what had it before; without this reka leaves it on the page and a keyboard user starts over.
import { watch } from 'vue'

// An entry of a menu goes with the menu: the button that opened it takes its place.
function lasting(element) {
  const trigger = element?.closest('[role="menu"]')?.getAttribute('aria-labelledby')
  return (trigger && document.getElementById(trigger)) || element
}

export function useFocusReturn(open) {
  let opener = null
  watch(open, (isOpen) => isOpen && (opener = lasting(document.activeElement)), { immediate: true, flush: 'sync' })
  return (event) => {
    if (!opener?.isConnected || opener === document.body) return
    event.preventDefault()
    opener.focus({ preventScroll: true })
  }
}
