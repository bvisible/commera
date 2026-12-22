//// Neoffice — added file (no upstream equivalent): a window opened by our own `open`, with no reka trigger, gives the focus
//// back to what had it before; without this reka leaves it on the page and a keyboard user starts over.
import { watch } from 'vue'

export function useFocusReturn(open) {
  let opener = null
  watch(open, (isOpen) => isOpen && (opener = document.activeElement), { immediate: true, flush: 'sync' })
  return (event) => {
    if (!opener?.isConnected || opener === document.body) return
    event.preventDefault()
    opener.focus({ preventScroll: true })
  }
}
