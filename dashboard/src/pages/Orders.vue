<script setup>
import { computed, onBeforeUnmount, watch } from 'vue' //// Neoffice — the ticked orders told to Nora
import { usePageQuery } from '../utils/pageWidth'
import { Button, toast } from 'frappe-ui'
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import ResourceList from '../components/list/ResourceList.vue'
import ResponsiveButton from '../components/ResponsiveButton.vue' //// Neoffice — « Export »
import StatusBadge from '../components/StatusBadge.vue'
import OrderStateBadge from '../components/order/OrderStateBadge.vue' //// Neoffice
import OrderExportDialog from '../components/order/OrderExportDialog.vue' //// Neoffice
import OrderPaymentStatus from '../components/order/OrderPaymentStatus.vue'
import { narrowOrders, useOrderExport } from '../components/order/orderExport' //// Neoffice
import { foundOrderRoute } from '../components/order/parcelPapers' //// Neoffice — a return label scanned in the search
import { usePapersPrinter } from '../components/order/returnSheet' //// Neoffice — the slip, and the return sheet with it
import NeoCartList from '../components/neo/NeoCartList.vue' //// Neoffice — the carts nobody ordered
import { SORT_CHOICES } from '../components/order/orderView'
import { useAdminAction } from '../data/api'
import { canPublish } from '../data/boot' //// Neoffice
import { useResourceList } from '../data/useResourceList'
import { count, moneyIn, shortDate } from '../data/format' //// Neoffice — count
import { __ } from '../data/translation'
import { useBulkAction } from '../utils/useBulkAction'
import { ia } from '../ia/store'
//// Neoffice — the ticked orders are told to Nora (see `watch` below)
import { declareSelection } from '../data/nora'

// Each tab is a server-side rule (orders.build_order_tab): every order is in All and in exactly one other.
const TABS = [
  { label: __('All'), value: 'all' },
  { label: __('To ship'), value: 'to_ship', counted: true },
  { label: __('To collect', null, 'Store pickup'), value: 'to_collect', counted: true }, //// Neoffice — never shipped
  { label: __('Unpaid'), value: 'unpaid', counted: true },
  { label: __('Shipped'), value: 'shipped' },
  //// Neoffice — a tab across the others: the orders with a return to answer or to receive (orders.RETURNS_TAB).
  { label: __('Returns'), value: 'returns', counted: true },
  { label: __('Closed'), value: 'closed' },
  ...(canPublish ? [{ label: __('Carts'), value: 'carts' }] : []), //// Neoffice — what nobody ordered (admin/neo_carts.py)
]

// What an empty tab says when nothing but the tab narrows the list.
const EMPTY_TABS = {
  to_ship: { title: __('Nothing to ship'), description: __('Orders waiting to be packed and sent show up here.') },
  //// Neoffice
  to_collect: { title: __('Nothing to collect', null, 'Store pickup'), description: __('Orders their buyers collect in store show up here until they are handed over.') },
  unpaid: { title: __('No unpaid orders'), description: __('Orders waiting for their payment show up here.') },
  shipped: { title: __('Nothing on its way'), description: __('Orders that have left your store show up here.') },
  //// Neoffice
  returns: { title: __('No return to handle'), description: __('Orders whose buyer asks to send items back show up here.') },
  closed: { title: __('No closed orders'), description: __('Delivered, returned, and cancelled orders show up here.') },
  carts: { title: __('No cart is waiting'), description: __('What shoppers put in their cart without ordering shows up here.') }, //// Neoffice
}

const FILTER_FIELDS = [
  { fieldname: 'transaction_date', label: __('Date'), fieldtype: 'Date' },
  { fieldname: 'customer', label: __('Customer'), fieldtype: 'Link', options: 'Customer' },
  { fieldname: 'grand_total', label: __('Total'), fieldtype: 'Currency' },
  { fieldname: 'custom_ecommerce_payment_mode', label: __('Payment method'), fieldtype: 'Link', options: 'Mode of Payment' },
]

const list = useResourceList({
  endpoint: 'orders.get_orders',
  rowsKey: 'orders',
  tabs: TABS,
  emptyTabs: EMPTY_TABS,
  emptyMessages: {
    searchAll: (q) => __('No orders match "{0}"', [q]),
    searchInTab: (q, tabLabel) => __('No orders match "{0}" in {1}', [q, tabLabel]),
    filters: __('No orders match these filters'),
  },
  defaultSort: { key: 'date', direction: 'desc' },
  ascSortKeys: ['customer'],
  filterFields: FILTER_FIELDS,
  quiet: true,
  extraQuery: { stage: '' },
  //// Neoffice — narrowOrders holds upstream's own words: the export asks with them too.
  params: ({ page, pageSize, ...state }) => ({
    ...narrowOrders(state),
    start: (page - 1) * pageSize,
    page_length: pageSize, //// Neoffice — upstream lists the sort and the filters here: narrowOrders holds them
  }),
})

const { request: ordersRequest, rows, tab, stage, selection, listView, endSelecting } = list

//// Neoffice — the orders ticked here are told to Nora's chat as facts (so "prepare the shipping of these orders" knows
//// which ones); a page that is left takes them back, so they never follow the merchant to another page.
watch(selection, (names) => declareSelection('Sales Order', names), { deep: true })
onBeforeUnmount(() => declareSelection('Sales Order', []))

const { isExporting, exportView, exportNarrowed } = useOrderExport(list, TABS) //// Neoffice — the export's window

// Below lg the sidebar leaves under 500px, so rows stack under the order cell.
const isStacked = usePageQuery('(max-width: 1023.98px)')
const isWide = usePageQuery('(min-width: 1280px)')
// From xl every cell is one line, so a row needs no more than this.
const COMPACT_ROW_HEIGHT = 48

// Date and Units drop below xl; below lg the id, date and both states stack under the customer.
//// Neoffice — computed: nothing ships in the tab of the orders collected in store
const columns = computed(() => [
  { key: 'order', label: __('Order'), width: { base: 'minmax(0,1fr)', lg: '10.5rem', xl: '11rem' } },
  { key: 'date', label: __('Date'), width: '5.5rem', hideBelow: 'xl', sortKey: 'date' },
  {
    key: 'customer',
    label: __('Customer'),
    width: { lg: 'minmax(9rem,1fr)', xl: 'minmax(8rem,1.5fr)' },
    hideBelow: 'lg',
    sortKey: 'customer',
  },
  { key: 'payment', label: __('Payment'), width: { lg: '8rem', xl: 'minmax(9rem,1fr)' }, hideBelow: 'lg', cellClass: 'text-base' },
  {
    key: 'shipping',
    label: tab.value === 'to_collect' ? __('Pickup', null, 'Store pickup') : __('Shipping'), //// Neoffice
    width: { lg: '9.5rem', xl: 'minmax(10rem,1fr)' },
    hideBelow: 'lg',
  },
  { key: 'units', label: __('Units'), width: '4.5rem', hideBelow: 'xl', align: 'end' },
  { key: 'total', label: __('Total'), width: { base: 'auto', lg: '6rem', xl: '7rem' }, align: 'end', sortKey: 'total' },
]) //// Neoffice — computed

const STAGES = [
  { id: '', label: __('All') },
  { id: 'confirm', label: __('Awaiting confirmation') },
  { id: 'pack', label: __('Confirmed') },
]

//// Neoffice — the stages of the orders collected in store, each with how many stand there (orders.count_pickup_stages)
const stages = computed(() => {
  if (tab.value !== 'to_collect') return tab.value === 'to_ship' ? STAGES : []
  const counts = ordersRequest.data?.stage_counts ?? {}
  const named = (id, label) => ({ id, label: counts[id] == null ? label : `${label} · ${count(counts[id])}` })
  return [
    { id: '', label: __('All') },
    named('prepare', __('To prepare', null, 'Store pickup')),
    named('ready', __('Ready', null, 'Several orders to collect')),
  ]
})
// A stage belongs to its tab.
watch(tab, () => (stage.value = ''))
////

const selectedLabel = (count) => (count === 1 ? __('1 order selected') : __('{0} orders selected', [count]))

const fulfilAction = useAdminAction('orders.fulfil_order', { quiet: true })
const { running: bulkRunning, run: runBulk } = useBulkAction()

const selectedPickups = computed(() => {
  return [...selection.value].filter(isPickup).length //// Neoffice — isPickup: markShipped asks it too
})
const isPickup = (name) => Boolean(rows.value.find((row) => row.name === name)?.is_store_pickup) //// Neoffice
//// Neoffice — upstream has a word for a selection of pickups alone too: ours has its own button, « Mark as ready »
const fulfilLabel = computed(() => (selectedPickups.value ? __('Mark as shipped or ready') : __('Mark as shipped')))

// There is no bulk-fulfil endpoint (fulfil_order ships one order at a time), so it is one call
// per order, and a refusal is reported with the rest rather than stopping half way.
async function markShipped() {
  const view = listView.value
  const hasPickups = selectedPickups.value > 0
  //// Neoffice — an order collected in store is made ready by our own method: the server refuses to ship it
  await runBulk('Mark as shipped', [...selection.value], (name) => (isPickup(name) ? readyAction : fulfilAction).submit({ sales_order: name }), {
    sentences: hasPickups
      ? {
          all: (count) => (count === 1 ? __('1 order updated') : __('{0} orders updated', [count])),
          some: (done, total, failed) => __('{0} of {1} orders updated. {2} failed', [done, total, failed]),
        }
      : {
          all: (count) => (count === 1 ? __('1 order marked as shipped') : __('{0} orders marked as shipped', [count])),
          some: (done, total, failed) => __('{0} of {1} orders marked as shipped. {2} failed', [done, total, failed]),
        },
    after: ({ failed }) => {
      if (view === listView.value) {
        selection.value = failed.map(({ item }) => item)
        if (!failed.length) endSelecting()
      }
      return ordersRequest.reload()
    },
  })
}

//// Neoffice — the orders collected in store, marked ready one by one: each buyer is told by e-mail (orders/neo_pickup.py)
const readyAction = useAdminAction('neo_pickup.mark_pickup_ready', { quiet: true })

async function markReady() {
  const view = listView.value
  const alreadyReady = new Set(rows.value.filter((row) => row.state.key === 'delivery_note_drafted').map((row) => row.name))
  const names = selection.value.filter((name) => !alreadyReady.has(name))
  if (!names.length) {
    toast.info(__('These orders are already ready.'))
    return
  }
  await runBulk('Ready', names, (name) => readyAction.submit({ sales_order: name }), {
    sentences: {
      all: (total) => (total === 1 ? __('1 order ready for its buyer') : __('{0} orders ready for their buyers', [total])),
      some: (done, total, failed) => __('{0} of {1} orders ready. {2} failed', [done, total, failed]),
    },
    after: ({ failed }) => {
      if (view === listView.value) {
        selection.value = failed.map(({ item }) => item)
        if (!failed.length) endSelecting()
      }
      return ordersRequest.reload()
    },
  })
}
////

// A packing slip is the Delivery Note, not the invoice: a prepaid order is invoiced at payment,
// long before anything is packed.
function printDeliveryNotes() {
  const ordersByName = new Map(rows.value.map((row) => [row.name, row]))
  const deliveryNotes = []
  const nothingToPrint = []

  for (const name of selection.value) {
    const deliveries = ordersByName.get(name)?.deliveries ?? []
    if (deliveries.length) deliveryNotes.push(...deliveries)
    else nothingToPrint.push(name)
  }

  if (!deliveryNotes.length) {
    if (nothingToPrint.length) {
      toast.warning(__('Start packing or ship {0} before printing packing slips.', [nothingToPrint.join(', ')]))
    }
    return
  }

  // Named, not silently dropped — otherwise a mixed selection prints short and
  // the merchant packs one parcel fewer than they selected.
  if (nothingToPrint.length) {
    toast.warning(
      __('Skipped {0} (not packed yet). Printing packing slips for the rest.', [nothingToPrint.join(', ')]),
    )
  }

  printPapers(deliveryNotes) //// Neoffice
}
const { print: printPapers } = usePapersPrinter() //// Neoffice
</script>

<template>
  <!-- A shopper places their own order (the ownership rule in commera/orders/access.py): nothing to create here. -->
  <!-- //// Neoffice — desk and till orders are not listed here; upstream had no export -->
  <AppPageHeader :title="__('Website orders')">
    <template #actions>
      <ResponsiveButton v-if="tab !== 'carts'" :label="__('Export')" icon="lucide-download" variant="subtle" theme="gray" size="md" @click="isExporting = true" />
    </template>
  </AppPageHeader>
  <OrderExportDialog v-model:open="isExporting" :view="exportView" :narrowed="exportNarrowed" />

  <PageBody>
    <NeoCartList v-if="tab === 'carts'" :list="list" /><!-- //// Neoffice -->
    <!-- Keep each `min-w` above its columns' sum or the customer track collapses. -->
    <!-- //// Neoffice — :empty-description below: website orders only; :row-route: an order found by its parcel's label opens on it -->
    <ResourceList
      v-else
      :list="list"
      :columns="columns"
      :row-route="(item) => foundOrderRoute(item.name, list.search.value)"
      :row-height="isStacked ? null : isWide ? COMPACT_ROW_HEIGHT : ia.density"
      row-class="max-lg:py-3"
      list-class="lg:min-w-[45rem] xl:min-w-[55rem]"
      :search-placeholder="__('Search orders')"
      filter-doctype="Sales Order"
      :sort-choices="SORT_CHOICES"
      selectable
      :bulk-selected-label="selectedLabel"
      :bulk-empty-label="__('Select orders to act on them')"
      :bulk-busy="Boolean(bulkRunning)"
      :skeleton="{ lines: isStacked ? 3 : 1, rowClass: 'max-lg:py-3' }"
      empty-icon="lucide-shopping-bag"
      :empty-title="__('No orders yet')"
      :empty-description="__('Orders placed on your website show up here.')"
      :empty-filtered-icon="list.empty.value.isSearched ? 'lucide-search-x' : 'lucide-inbox'"
      :search-all-label="__('Search all orders')"
    >
      <template #subtoolbar>
        <!-- //// Neoffice — `stages`: the tab of the orders collected in store has its own -->
        <div
          v-if="stages.length"
          class="mt-2 flex flex-wrap gap-1"
          role="group"
          :aria-label="tab === 'to_collect' ? __('Pickup stage') : __('Shipping stage')"
        >
          <Button
            v-for="choice in stages /* //// Neoffice */"
            :key="choice.id"
            :label="choice.label"
            :aria-pressed="stage === choice.id"
            :variant="stage === choice.id ? 'subtle' : 'ghost'"
            @click="stage = choice.id"
          />
        </div>
      </template>

      <template #bulk-actions>
        <!-- //// Neoffice — nothing ships when every ticked order is collected in store: our « Ready », which skips those already ready -->
        <Button v-if="tab === 'to_collect' || (selection.length && selectedPickups === selection.length)" :label="__('Mark as ready', null, 'Store pickup')" :loading="bulkRunning === 'Ready'" @click="markReady" />
        <Button v-else :label="fulfilLabel" :loading="bulkRunning === 'Mark as shipped'" @click="markShipped" />
        <Button :label="__('Print packing slips')" @click="printDeliveryNotes" />
      </template>

      <template #cell-order="{ item }">
        <div class="min-w-0 lg:hidden">
          <p class="truncate text-base-medium text-ink-gray-8" dir="auto">{{ item.customer }}</p>
          <p class="truncate text-sm text-ink-gray-6 tabular-nums">
            {{ item.name }} · {{ shortDate(item.placed_on) }}
          </p>
          <div class="mt-1.5 flex flex-wrap items-center gap-1.5 text-sm">
            <OrderPaymentStatus :state="item.payment_state" />
            <!-- //// Neoffice — a return to handle is said first; OrderStateBadge: an order collected in store -->
            <StatusBadge v-if="item.return_state" :status="item.return_state.key" :label="item.return_state.label" />
            <OrderStateBadge v-else :state="item.state" />
          </div>
        </div>
        <div class="min-w-0 max-lg:hidden">
          <p class="truncate text-base-medium text-ink-gray-8 tabular-nums">{{ item.name }}</p>
          <p class="mt-0.5 truncate text-sm text-ink-gray-6 tabular-nums xl:hidden">{{ shortDate(item.placed_on) }}</p>
        </div>
      </template>

      <template #cell-date="{ item }">
        <span class="text-base text-ink-gray-7 tabular-nums">{{ shortDate(item.placed_on) }}</span>
      </template>

      <template #cell-customer="{ item }">
        <span class="truncate text-base text-ink-gray-8" dir="auto" :title="item.customer">{{ item.customer }}</span>
      </template>

      <template #cell-payment="{ item }">
        <OrderPaymentStatus :state="item.payment_state" />
      </template>

      <template #cell-shipping="{ item }">
        <!-- //// Neoffice — a return to handle is said first; OrderStateBadge: an order collected in store -->
        <StatusBadge v-if="item.return_state" :status="item.return_state.key" :label="item.return_state.label" />
        <OrderStateBadge v-else :state="item.state" />
      </template>

      <template #cell-units="{ item }">
        <span class="text-base text-ink-gray-7 tabular-nums">{{ item.item_count }}</span>
      </template>

      <template #cell-total="{ item }">
        <span
          class="text-base tabular-nums"
          :class="item.state.key === 'cancelled' ? 'text-ink-gray-5 line-through' : 'text-ink-gray-8'"
        >
          {{ moneyIn(item.total, item.currency) }}
        </span>
      </template>
    </ResourceList>
  </PageBody>
</template>
