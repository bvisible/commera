//// Neoffice — added file (no upstream equivalent). Escape steps a settings screen back, one layer at a time.
import { onBeforeUnmount, onMounted } from 'vue'

// reka marks every open dialog, menu and list with this, in the order they opened: the last is on top.
const LAYER = '[data-dismissable-layer]'

export function isTopLayer(layers, own) {
  // A screen drawn on the page (Settings is one since 2026-12-22) sits in no layer: it owns Escape while nothing is open over it.
  if (!own) return layers.length === 0
  return layers.length > 0 && layers[layers.length - 1] === own
}

// Escape belongs to the top layer. Only when that is the dialog this screen sits in (or, on a page, no layer at all) does it go back a level.
export function createEscapeHandler(getElement, stepBack, getLayers = () => Array.from(document.querySelectorAll(LAYER))) {
  return function onKeydown(event) {
    if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
    const own = getElement()?.closest?.(LAYER) ?? null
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
