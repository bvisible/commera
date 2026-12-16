// //// Neoffice — added file (no upstream equivalent): the stocks the shop sells from (the store, a supplier).
import { computed, ref } from 'vue'
import { createAdminCaller } from './adminCaller'
import { wasAborted } from './api'

// A module-level store, like the pickup locations: the product page reads the same answer.
const screen = ref(null)
const loadError = ref(null)

const { attempt, call, loading } = createAdminCaller('stock_sources.')

const sources = computed(() => screen.value?.sources ?? [])
const enabled = computed(() => Boolean(screen.value?.enable_multi_warehouse))

async function load() {
  const { data, error } = await attempt('get_stock_settings', {}, { quiet: true })
  if (wasAborted(error)) return
  loadError.value = error
  if (data) screen.value = data
}

// Every write answers with the whole screen, which is adopted as it is.
async function mutate(method, params = {}) {
  const data = await call(method, params)
  if (data) screen.value = data
  return data
}

export const stockSources = { screen, loadError, loading, enabled, sources, load, mutate }
