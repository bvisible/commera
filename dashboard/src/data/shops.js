//// Neoffice — added file (no upstream equivalent).
// The shops of the ERP (commera.api.admin.shops), read once for Settings → Shops, the figure beside it in the window's list and the products list.
import { computed, ref, shallowRef } from 'vue'
import { createAdminCaller } from './adminCaller'
import { closedPill } from './closure'
import { __ } from './translation'
import { domainStateOf } from '../utils/shopAddress'

const { attempt } = createAdminCaller('shops.')

export const shopsPage = shallowRef(null)
export const shopsError = ref(null)
let reading = null

export function loadShops() {
  reading ??= attempt('get_shops', {}, { quiet: true }).then(({ data, error }) => {
    if (data) shopsPage.value = data
    shopsError.value = error
    reading = null
  })
  return reading
}

// What a report or a list asks before it offers to read one shop alone.
export const severalShops = computed(() => (shopsPage.value?.shops?.length ?? 0) > 1)

export const loadShopsOnce = () => (shopsPage.value ? Promise.resolve() : loadShops())

// Every write answers with the shop as it now is; the error comes back for the field that caused it.
export const callShops = (method, params) => attempt(method, params, { quiet: true })
const doors = createAdminCaller('closure.')
export const callClosure = (method, params) => doors.attempt(method, params, { quiet: true })

// Its address answers: until the domain leads here, a link to it would open nothing.
export const canVisitShop = (shop) => shop.state !== 'offline' && domainStateOf(shop) === 'ok'

export function shopState(shop) {
  if (shop.state === 'offline') return { label: __('Offline', null, 'A shop'), tone: 'muted' }
  if (shop.closed) return closedPill(shop.closed)
  const domain = domainStateOf(shop)
  if (domain === 'unchecked') return { label: __('Not checked yet'), tone: 'muted' }
  if (domain === 'error') return { label: __('Certificate not ready'), tone: 'warn' }
  if (domain !== 'ok') return { label: __('Domain to connect'), tone: 'warn' }
  return { label: __('Open', null, 'A shop'), tone: 'success' }
}
