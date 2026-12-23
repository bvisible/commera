//// Neoffice — added file (no upstream equivalent): the tabs of a page whose first ones are the blocks of one long pane. A click
//// goes to the block, scrolling marks the one in view; the others each have their own pane. The address names the tab opened.
import { computed, nextTick, ref, watch } from 'vue'
import { useEventListener } from '@vueuse/core'
import { prefersReducedMotion } from './reveal'
import { useRecordTab } from './recordTab'

const HOLD_MS = 900
const REACH = 48
const twoFrames = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))

/** `tabs`: [{ id, label, section }], `section` being the DOM id of the block; `body`: the element that holds the panes. */
export function useSectionTabs(tabs, body) {
  const opened = useRecordTab(tabs)
  const marked = ref('')
  const first = () => tabs.value[0]?.id
  const find = (id) => tabs.value.find((row) => row.id === id)
  const pane = computed(() => (find(opened.value)?.section ? first() : opened.value))
  const tab = computed({
    get: () => (pane.value === first() ? marked.value || first() : opened.value),
    set: open,
  })

  // A tab clicked stays marked while the page moves, even when its block is too near the end to reach the top.
  let heldUntil = 0
  async function open(id, { smooth = true } = {}) {
    const moves = pane.value !== first()
    opened.value = id
    if (id !== first() && !find(id)?.section) return
    marked.value = id
    heldUntil = Date.now() + HOLD_MS
    if (moves) await twoFrames()
    else await nextTick()
    const block = id === first() ? body.value : document.getElementById(find(id).section)
    block?.scrollIntoView({ block: 'start', behavior: smooth && !moves && !prefersReducedMotion() ? 'smooth' : 'auto' })
  }

  function mark(scroller) {
    if (pane.value !== first() || Date.now() < heldUntil) return
    const top = scroller.getBoundingClientRect().top
    const blocks = tabs.value.filter((row) => row.section && document.getElementById(row.section))
    const passed = blocks.filter((row) => document.getElementById(row.section).getBoundingClientRect().top - top <= REACH)
    const atEnd = scroller.scrollTop > 0 && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1
    marked.value = (atEnd ? blocks.at(-1) : passed.at(-1))?.id ?? first()
  }
  // Which pane scrolls depends on the width (the page's own, or the app's column on a phone): heard on its way down.
  let frame = 0
  useEventListener(
    window,
    'scroll',
    ({ target }) => {
      if (!(target instanceof Element) || !target.contains(body.value)) return
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => mark(target))
    },
    { capture: true, passive: true },
  )

  // A link to a block goes to it once the page is drawn.
  watch(body, (element) => element && find(opened.value)?.section && twoFrames().then(() => open(opened.value, { smooth: false })), {
    flush: 'post',
  })
  watch(pane, () => pane.value !== first() && body.value?.closest('[data-reka-scroll-area-viewport]')?.scrollTo({ top: 0 }))

  return { tab, pane, afterTab: twoFrames }
}
