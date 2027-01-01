import { language } from '../../data/boot.js'
import { count, formatDate, statusTheme } from '../../data/format.js'
import { __ } from '../../data/translation.js'
import { pickupTheme } from './pickupView.js' //// Neoffice

export const PACKAGE_STATUS = {
  in_progress: { label: () => __('Packing'), theme: 'blue', icon: 'lucide-package-open' },
  on_hold: { label: () => __('On hold'), theme: 'red', icon: 'lucide-circle-pause' },
  fulfilled: { label: () => __('Shipped'), theme: 'gray', icon: 'lucide-truck' },
  delivered: { label: () => __('Delivered'), theme: 'green', icon: 'lucide-circle-check' },
  //// Neoffice — its goods came back, in part or whole
  partially_returned: { label: () => __('Partially returned'), theme: 'gray', icon: 'lucide-undo-2' },
  returned: { label: () => __('Returned'), theme: 'gray', icon: 'lucide-undo-2' },
}

const PICKUP_PACKAGE_STATUS = {
  ...PACKAGE_STATUS,
  fulfilled: { label: () => __('Ready for pickup'), theme: 'blue', icon: 'lucide-package-check' },
  delivered: { label: () => __('Picked up'), theme: 'green', icon: 'lucide-circle-check' },
}

export const ORDER_STATUS_META = {
  confirmation_pending: { label: () => __('Confirmation pending'), theme: 'amber' },
  unfulfilled: { label: () => __('To ship'), theme: 'amber' },
  in_progress: { label: () => __('Packing'), theme: 'blue' },
  partially_fulfilled: { label: () => __('Partly shipped'), theme: 'amber' },
  fulfilled: { label: () => __('Shipped'), theme: 'gray' },
  delivered: { label: () => __('Delivered'), theme: 'green' },
  cancelled: { label: () => __('Cancelled'), theme: 'red' },
  closed: { label: () => __('Closed'), theme: 'gray' },
  partially_returned: { label: () => __('Partially returned'), theme: 'gray' },
  returned: { label: () => __('Returned'), theme: 'gray' },
}

const PICKUP_ORDER_STATUS_META = {
  ...ORDER_STATUS_META,
  unfulfilled: { label: () => __('To prepare'), theme: 'amber' },
  partially_fulfilled: { label: () => __('Partly ready'), theme: 'amber' },
  fulfilled: { label: () => __('Ready for pickup'), theme: 'blue' },
  delivered: { label: () => __('Picked up'), theme: 'green' },
}

const DELIVERY_HOLD_REASONS = ['Address needs checking', 'Courier pickup delayed']

export const HOLD_REASONS = [
  'Waiting for stock',
  'Address needs checking',
  'Customer asked to wait',
  'Courier pickup delayed',
  'Other',
]

//// Neoffice — upstream lists the couriers of India. Ours are those of a Swiss shop. A courier without a `link` publishes
//// no address its parcels can be opened at from their number alone: the merchant pastes the one it was given.
export const COURIERS = [
  { label: 'La Poste', value: 'La Poste', link: 'https://www.post.ch/swisspost-tracking?formattedParcelCodes=' },
  { label: 'DHL', value: 'DHL', link: 'https://www.dhl.com/ch-fr/home/suivi.html?tracking-id=' },
  { label: 'DPD', value: 'DPD', link: '' },
  { label: 'FedEx', value: 'FedEx', link: 'https://www.fedex.com/fedextrack/?trknbr=' },
  { label: 'GLS', value: 'GLS', link: '' },
  { label: 'Planzer', value: 'Planzer', link: '' },
  { label: 'UPS', value: 'UPS', link: 'https://www.ups.com/track?tracknum=' },
  { label: __('Other courier'), value: 'Other', link: '' },
]

export const holdReasonsFor = (order) =>
  order?.is_store_pickup ? HOLD_REASONS.filter((reason) => !DELIVERY_HOLD_REASONS.includes(reason)) : HOLD_REASONS

//// Neoffice — added function: what the tracking window saves. A courier the list does not know keeps the name it had.
export function trackingOf(form, current) {
  const courier = COURIERS.find((option) => option.value === form.courier)
  const number = form.number.trim()
  const known = courier && courier.value !== 'Other'
  const ownName = COURIERS.some((option) => option.value === current?.courier) ? '' : current?.courier
  return {
    courier: known ? courier.value : ownName || __('Courier'),
    number,
    url: courier?.link ? courier.link + encodeURIComponent(number.replace(/\s+/g, '')) : form.url.trim(),
  }
}

//// Neoffice — upstream offers UPI, which no Swiss buyer has: a card and TWINT in its place.
export const PAYMENT_METHODS = ['Cash', 'Card', 'TWINT', 'Bank transfer', 'Courier remittance']

export const paymentMethodsFor = (order) =>
  order?.is_store_pickup ? PAYMENT_METHODS.filter((method) => method !== 'Courier remittance') : PAYMENT_METHODS

const dayAndMonth = new Intl.DateTimeFormat([language, 'en'], {
  day: 'numeric',
  month: 'short',
  timeZone: 'UTC',
  calendar: 'gregory',
  numberingSystem: 'latn',
})

const timeOfDay = new Intl.DateTimeFormat([language, 'en'], {
  hour: 'numeric',
  minute: '2-digit',
  //// Neoffice — the language decides between 2:44 PM and 14:44; upstream wrote AM and PM in every one.
  numberingSystem: 'latn',
})

function parseLocalDateTime(value) {
  const raw = String(value ?? '').trim()
  if (!raw) return null
  const normalized = raw.includes('T') ? raw : raw.replace(' ', 'T')
  const parsed = new Date(normalized)
  return Number.isNaN(parsed.getTime()) ? null : parsed
}

/** "10:42 AM" for today, "Nov 14" for any other day this year, full date for other years. */
export function whenTime(value, now = new Date()) {
  if (!value) return '—'
  const raw = String(value).trim()
  const hasTime = raw.length > 10
  const parsed = parseLocalDateTime(raw)
  if (hasTime && parsed) {
    const sameDay =
      parsed.getFullYear() === now.getFullYear() &&
      parsed.getMonth() === now.getMonth() &&
      parsed.getDate() === now.getDate()
    if (sameDay) return timeOfDay.format(parsed)
  }
  const isoDay = raw.slice(0, 10)
  const utcDay = new Date(`${isoDay}T00:00:00Z`)
  if (Number.isNaN(utcDay.getTime())) return '—'
  if (utcDay.getUTCFullYear() !== now.getFullYear()) return formatDate(isoDay, 'medium')
  return dayAndMonth.format(utcDay)
}

export function unitsLabel(value) {
  const n = Number(value) || 0
  return n === 1 ? __('1 unit') : __('{0} units', [count(n)])
}

export function sumLinesUnits(lines) {
  return Math.round((lines ?? []).reduce((sum, line) => sum + (Number(line.qty) || 0), 0) * 1e6) / 1e6
}

/** True when lines can be split into a non-empty strict subset (2+ rows or any row with qty > 1). */
export function hasSplittableLines(lines) {
  const positive = (lines ?? []).filter((line) => (Number(line.qty) || 0) > 0)
  return positive.length > 1 || positive.some((line) => (Number(line.qty) || 0) > 1)
}

export function packageStatusOf(pkg) {
  //// Neoffice — once all of it came back, nothing is left to track, nor to mark as delivered
  if (pkg?.per_returned) return pkg.per_returned >= 100 ? 'returned' : 'partially_returned'
  return pkg?.held ? 'on_hold' : pkg?.status || 'in_progress'
}

export function packageStatusMeta(pkg, isStorePickup = false) {
  const statuses = isStorePickup ? PICKUP_PACKAGE_STATUS : PACKAGE_STATUS
  return statuses[packageStatusOf(pkg)] ?? statuses.in_progress
}

/** "#00012" on phones for "SAL-ORD-2026-00012", otherwise the full name. */
export function shortOrderName(name) {
  const match = String(name ?? '').match(/-(\d+)$/)
  return match ? `#${match[1]}` : String(name ?? '')
}

/** "Standard Delivery" -> "Standard delivery". */
export function sentenceCase(text) {
  const value = String(text ?? '').trim()
  if (!value) return ''
  return value.charAt(0).toUpperCase() + value.slice(1).toLowerCase()
}

/** Split an email where a line may break: after "." and "-" in the local part, and before "@". */
export function emailBreakParts(email) {
  const value = String(email ?? '')
  const atIndex = value.indexOf('@')
  if (atIndex === -1) return [value]
  const local = value.slice(0, atIndex)
  const domain = value.slice(atIndex)
  return [...local.split(/(?<=[.-])/).filter(Boolean), domain]
}

export function collectionError(value, due, money) {
  const amount = Number(value)
  if (!Number.isFinite(amount) || amount <= 0) return __('Enter an amount above zero.')
  return amount > due ? __('Only {0} remains. Enter {0} or less.', [money(due)]) : ''
}

export function orderDueAmount(order) {
  if (order?.amount_due != null) return Number(order.amount_due)
  const total = Number(order?.payable_total ?? order?.grand_total) || 0
  const paid = Number(order?.paid_amount) || 0
  return Math.max(total - paid, 0)
}

/** Derive the Order Detail header status badge from real packages and order state. */
export function deriveOrderFulfilmentStatus(order) {
  const stateKey = order?.state?.key
  //// Neoffice — an order collected in store has its own steps: the server's words (orders/neo_lifecycle.py).
  if (order?.pickup) {
    return { label: () => order.state.label, theme: pickupTheme(stateKey), icon: 'lucide-store' }
  }
  const statusMeta = order?.is_store_pickup ? PICKUP_ORDER_STATUS_META : ORDER_STATUS_META
  if (stateKey === 'cancelled') return statusMeta.cancelled
  if (stateKey === 'partially_returned') return statusMeta.partially_returned
  if (stateKey === 'returned') return statusMeta.returned
  if (stateKey === 'Closed') return statusMeta.closed
  if (stateKey === 'confirmation_pending') return statusMeta.confirmation_pending

  //// Neoffice — gift cards alone travel by email: the server's own word, nothing is shipped nor delivered. Before upstream's
  //// line, which writes one that waits for its payment in gray.
  if (order?.owes_no_delivery && !order.packages?.length) {
    return { label: () => order.state.label, theme: stateKey === 'delivered' ? 'green' : 'amber' }
  }
  if (order?.needs_shipping === false) return { label: () => order.state.label, theme: statusTheme(stateKey) }

  const packages = order?.packages ?? []
  const poolUnits = sumLinesUnits(order?.unfulfilled_lines)

  if (!packages.length) {
    if (stateKey === 'delivered') return statusMeta.delivered
    if (stateKey === 'fulfilled' || stateKey === 'shipped') return statusMeta.fulfilled
    return statusMeta.unfulfilled
  }

  const statuses = [...packages.map((pkg) => pkg.status), ...(poolUnits > 0 ? ['unfulfilled'] : [])]
  if (statuses.every((status) => status === 'delivered')) return statusMeta.delivered
  if (statuses.every((status) => status === 'fulfilled' || status === 'delivered')) return statusMeta.fulfilled
  if (statuses.some((status) => status === 'fulfilled' || status === 'delivered')) {
    return statusMeta.partially_fulfilled
  }
  if (statuses.includes('in_progress')) return statusMeta.in_progress
  return statusMeta.unfulfilled
}

/** Derive the Order Detail header payment badge; null for cancelled uncharged orders. */
export function deriveOrderPaymentBadge(order) {
  const key = order?.payment_state?.key
  if (order?.state?.key === 'cancelled' && key === 'not_charged') return null
  //// Neoffice — all of it came back before it was paid: it was badged « Payment due », with nothing to pay.
  if (key === 'not_charged') return { label: order.payment_state.label, theme: 'gray' }
  if (key === 'refunded') return { label: __('Refunded'), theme: 'gray' }
  if (key === 'partially_refunded') return { label: __('Partly refunded'), theme: 'gray' }
  const due = orderDueAmount(order)
  if (due <= 0 && (Number(order?.paid_amount) > 0 || key === 'paid')) {
    //// Neoffice — nobody paid an order at 0: upstream badged it « Paid », the server words what settled it.
    const settled = Number(order?.paid_amount) > 0 ? '' : order.payment_state.label
    return { label: settled || __('Paid'), theme: 'green' }
  }
  if (key === 'partially_paid') return { label: __('Partly paid'), theme: 'amber' }
  if (order?.is_cod || key === 'cod') {
    return { label: order?.is_store_pickup ? __('Pay at pickup') : __('Cash on delivery'), theme: 'amber' }
  }
  if (key === 'at_pickup') return { label: order.payment_state.label, theme: 'amber' } //// Neoffice
  return { label: __('Payment pending'), theme: 'amber' }
}

/** Reserve an item-value share for each courier; the final package collects the balance. */
export function packageCodAmount(order, pkg) {
  const due = orderDueAmount(order)
  if (!pkg || pkg.status === 'delivered') return { amount: 0, split: false }
  const pending = (order?.packages ?? []).filter((entry) => entry.status !== 'delivered')
  const split = pending.length > 1 || sumLinesUnits(order?.unfulfilled_lines) > 0
  if (!split) return { amount: due, split: false }
  const itemTotal = (pkg.lines ?? []).reduce((total, line) => total + (Number(line.amount) || 0), 0)
  const orderItems = Number(order?.total) || Number(order?.grand_total) || 1
  const share = itemTotal / orderItems
  return { amount: Math.min(due, Math.round(share * Number(order?.payable_total ?? order?.grand_total ?? 0) * 100) / 100), split: true }
}
