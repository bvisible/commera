//// Neoffice — added file (no upstream equivalent).
// What the export window says and asks for (api/admin/order_export.py).
import { computed, ref } from 'vue'
import { __ } from '../../data/translation.js'

// The tabs that split their orders by stage (api/admin/orders.narrow_to_tab).
export const STAGED_TABS = ['to_ship', 'to_collect']

// What the server narrows and sorts the list by: the list and its export ask with the same words.
export const narrowOrders = ({ tab, stage, search, sort, filters }) => ({
  stage: STAGED_TABS.includes(tab) && stage ? stage : undefined,
  status: tab === 'all' ? undefined : tab,
  search: search || undefined,
  sort_by: sort.key,
  sort_order: sort.direction,
  conditions: filters.length ? JSON.stringify(filters) : undefined,
})

// The export's window on the list's page: the view it speaks of, and what the list asks the server for.
export function useOrderExport({ tab, stage, search, sort, filters, total }, tabs) {
  const exportView = computed(() => ({
    label: tabs.find((choice) => choice.value === tab.value)?.label ?? '',
    count: total.value,
    isNarrowed: Boolean(search.value || filters.value.length || (STAGED_TABS.includes(tab.value) && stage.value)),
  }))
  const exportNarrowed = computed(() =>
    narrowOrders({ tab: tab.value, stage: stage.value, search: search.value, sort: sort.value, filters: filters.value }),
  )
  return { isExporting: ref(false), exportView, exportNarrowed }
}

export const ordersText = (count) => (count === 1 ? __('1 order') : __('{0} orders', [count]))

export function onScreenText(view) {
  const words = [view.label, ordersText(view.count)]
  return view.isNarrowed ? __('View “{0}”: {1}, with your filters.', words) : __('View “{0}”: {1}.', words)
}

export function actionText(count) {
  if (!count) return __('Export')
  return count === 1 ? __('Export 1 order') : __('Export {0} orders', [count])
}

const twoDigits = (number) => String(number).padStart(2, '0')
const dayText = (date) => `${date.getFullYear()}-${twoDigits(date.getMonth() + 1)}-${twoDigits(date.getDate())}`

// The month so far, the period a merchant closes their books on.
export const monthSoFar = (today = new Date()) => ({
  from: dayText(new Date(today.getFullYear(), today.getMonth(), 1)),
  to: dayText(today),
})

export const isPeriod = ({ from, to }) => Boolean(from && to && from <= to)

export function exportParams({ scope, period, per, format }, narrowed) {
  const asked = scope === 'period' ? { from_date: period.from, to_date: period.to } : narrowed
  const said = Object.entries({ per, file_format: format, ...asked }).filter(([, value]) => value !== undefined && value !== '')
  return new URLSearchParams(said)
}

// The name the server gave the file; an accented one comes in its second spelling.
export function fileNameOf(header, fallback) {
  const spelled = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(header ?? '')
  if (spelled) return decodeURIComponent(spelled[1])
  return /filename="?([^";]+)"?/.exec(header ?? '')?.[1] ?? fallback
}
