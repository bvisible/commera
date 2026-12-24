//// Neoffice — added file (no upstream equivalent). « Take an item from Neoffice »: the import's own list and run, without
// its steps. The import's state is shared, so an import left running is found again from either window.
import { computed, reactive, ref, watch } from 'vue'
import { addProduct } from './addProduct'
import { useAdminRead } from './api'
import { startErpnextImport } from './erpnextImport'
import { goToStep, imp, importsLanded, openImport, resetImport } from './importFlow'
import { createdProducts } from './importPhase'

/** Which window of « Add product » is open: '' none, 'choice', 'pick' or 'run'. The form of a new product stays upstream's. */
export const adding = reactive({ view: '' })

// Everything that opens the form asks where the product comes from first. In the same tick, so the form never sees it.
let isNewProduct = false
watch(
  () => addProduct.open,
  (open) => {
    if (!open || isNewProduct) return
    addProduct.open = false
    adding.view = 'choice'
  },
  { flush: 'sync' },
)

export function openNewProduct() {
  adding.view = ''
  isNewProduct = true
  addProduct.open = true
  isNewProduct = false
}

const isTaking = computed(() => imp.source === 'erpnext' && !imp.open)

/** A run that ended while no window showed it: the next opening shows it first. */
const isUnseen = ref(false)
export const noteUnseenEnd = () => (isUnseen.value = true)
watch(
  () => imp.open,
  (open) => {
    if (open) isUnseen.value = false
  },
)

// A question of its own: the import's list is not touched before the merchant chose to take an item.
const leftRequest = useAdminRead('erpnext_import.get_erpnext_import_preview', { immediate: false, quiet: true, params: () => ({ start: 0, page_length: 1 }) })
/** How many items are not in the shop yet, and how many of them cannot come; null until the answer is there. */
export const itemsLeft = ref(null)

/** The window opens on its choice, or on the run it was closed on. */
export async function beginChoice() {
  if (isTaking.value && (imp.phase === 'running' || (isUnseen.value && ['done', 'failed'].includes(imp.phase)))) {
    adding.view = 'run'
    return
  }
  itemsLeft.value = null
  const data = await leftRequest.fetch()
  if (data) itemsLeft.value = { total: data.total, skipped: data.skipped.length }
}

export function openTakeItems() {
  // A spreadsheet is being written: that run is shown, the two share one state.
  if (imp.phase === 'running') {
    if (isTaking.value) adding.view = 'run'
    else {
      adding.view = ''
      openImport()
    }
    return
  }
  resetImport()
  imp.source = 'erpnext'
  imp.hasSourceChoice = true
  goToStep('pick')
  adding.view = 'pick'
}

// Nothing is ticked in advance here: the merchant came for one item, or a few. The import ticks its proposal just before it
// says its list is ready: what was ticked until then is put back, in the same tick.
let tickedBefore = []
watch(
  () => imp.erpnext.selected,
  (_now, before) => (tickedBefore = before),
  { flush: 'sync' },
)
watch(
  () => imp.erpnext.selectionReady,
  (isReady) => {
    if (isReady && adding.view === 'pick') imp.erpnext.selected = tickedBefore
  },
  { flush: 'sync' },
)

export function openSheetImport() {
  adding.view = ''
  openImport()
  if (imp.phase !== 'idle' || imp.step !== 0) return
  // The source stays one step back: the import opened later from its own button still offers both.
  imp.source = 'csv'
  imp.hasSourceChoice = true
  goToStep('upload')
}

export function takeTicked() {
  goToStep('run')
  adding.view = 'run'
  startErpnextImport()
}

export function backToList() {
  // Some were added before it stopped: the list is read again without them.
  if (createdProducts(imp)) {
    importsLanded.value += 1
    openTakeItems()
    return
  }
  imp.phase = 'idle'
  goToStep('pick')
  adding.view = 'pick'
}

/** Closing never stops a run: it is found again at the next opening. */
export function closeTakeItems() {
  adding.view = ''
  if (imp.phase === 'running') return
  isUnseen.value = false
  if (createdProducts(imp)) importsLanded.value += 1
  resetImport()
}

export const addedRequest = useAdminRead('taken_items.get_added_products', {
  immediate: false,
  params: () => ({ log: imp.erpnext.log }),
})
