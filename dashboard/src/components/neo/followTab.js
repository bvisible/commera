//// Neoffice — added file (no upstream equivalent).
// A list reads its tab in the address once, when it opens. A link to one of its tabs, followed from the list itself (the bell,
// the settings over it), changes the address alone: the list goes to that tab too.
import { watch } from 'vue'
import { useRoute } from 'vue-router'

export function followTab(tab) {
  const route = useRoute()
  watch(
    () => route.query.tab,
    (asked) => {
      if (asked && asked !== tab.value) tab.value = String(asked)
    },
  )
}
