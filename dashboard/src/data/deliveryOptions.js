import { computed, ref } from 'vue'
import { createAdminCaller } from './adminCaller'
import { wasAborted } from './api'
//// Neoffice — the charge of a delivery band reads to the centime: 7.90 reads CHF7.90, never CHF8.
//// Upstream's `money` rounds to whole units. To remove when upstream's `money` keeps the cents of an amount that has some.
import { exactMoney as money } from './format'
import { __ } from './translation'
import { singleFlight } from '../utils/sequence'


const options = ref([])
const ruleRows = ref([])
const providers = ref([])
const offlineProvider = ref('')
const country = ref('')
const currency = ref('')
//// Neoffice — the shop's own admin reads this screen and changes nothing on it
const readOnly = ref(false)
//// Neoffice — the order totals are typed and read as a buyer reads them, tax included
const pricesIncludeTax = ref(false)
//// Neoffice — the Shipping Rule to complete before the shop's own fees are offered
const feeVatGap = ref(null)

// A refused read leaves `options` empty, which reads as "this store has no delivery
// options" unless the failure is kept.
const loadError = ref(null)
const loaded = ref(false)

const { attempt, call, loading } = createAdminCaller('delivery_options.')

const rowCounts = computed(() => {
  const counts = {}
  for (const row of ruleRows.value) counts[row.shipping_service] = (counts[row.shipping_service] ?? 0) + 1
  return counts
})

function apply(data) {
  if (!data) return

  options.value = data.options ?? []
  ruleRows.value = data.rule_rows ?? []
  providers.value = data.providers ?? []
  offlineProvider.value = data.offline_provider ?? ''
  country.value = data.country ?? ''
  currency.value = data.currency ?? ''
  readOnly.value = Boolean(data.read_only) //// Neoffice
  pricesIncludeTax.value = Boolean(data.prices_include_tax) //// Neoffice
  feeVatGap.value = data.fee_vat_gap ?? null //// Neoffice
}

async function load() {
  const { data, error } = await attempt('get_delivery_options')
  // A newer read of the same endpoint aborted this one, and its answer settles the state.
  if (wasAborted(error)) return
  loadError.value = error
  apply(data)
  // Only an answer counts as loaded: after a refusal the next open reads again.
  if (data) loaded.value = true
}

const loadOnce = singleFlight(async () => {
  if (!loaded.value) await load()
})

// Run a mutation and adopt the screen it returns, or null when the server refused it.
async function mutate(method, params = {}) {
  const data = await call(method, params)
  if (!data) return null

  apply(data)
  return data
}

export function useDeliveryOptions() {
  return {
    options,
    ruleRows,
    rowCounts,
    providers,
    offlineProvider,
    country,
    currency,
    readOnly, //// Neoffice
    pricesIncludeTax, //// Neoffice
    feeVatGap, //// Neoffice
    loadError,
    loaded,
    loading,
    load,
    loadOnce,
    mutate,
  }
}

export function chargeLabel(row) {
  //// Neoffice — the context: alone, « Free » is another app's « free to use ».
  return row.free_shipping || !Number(row.shipping_amount) ? __('Free', null, 'Price') : money(row.shipping_amount)
}
