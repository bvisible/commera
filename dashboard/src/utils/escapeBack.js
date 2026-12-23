//// Neoffice — added file (no upstream equivalent). Escape steps a settings screen back, one layer at a time.
import { onBeforeUnmount, onMounted } from 'vue'

// reka marks every open dialog, menu and list with this, in the order they opened: the last is on top.
const LAYER = '[data-dismissable-layer]'

export function isTopLayer(layers, own) {
  return Boolean(own) && layers.length > 0 && layers[layers.length - 1] === own
}

// Escape belongs to the top layer. Only when that is the dialog this screen sits in does it go back a level.
// A part of the settings stays made behind the one on screen: it leaves the key alone.
export function createEscapeHandler(getElement, stepBack, getLayers = () => Array.from(document.querySelectorAll(LAYER))) {
  return function onKeydown(event) {
    if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
    const element = getElement()
    if (element?.checkVisibility?.() === false) return
    const own = element?.closest?.(LAYER) ?? null
    if (!isTopLayer(getLayers(), own)) return
    event.preventDefault()
    event.stopPropagation()
    stepBack()
  }
}

// On the window, in the capture phase: reka listens on the window too, and would close the whole dialog first.
export function useEscapeBack(getElement, stepBack) {
  const onKeydown = createEscapeHandler(getElement, stepBack)
  onMounted(() => window.addEventListener('keydown', onKeydown, true))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown, true))
}
