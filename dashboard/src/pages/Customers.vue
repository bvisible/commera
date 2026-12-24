<script setup>
import { computed, watch } from 'vue'
import { parseFilters } from '@framework/ui/Filter'
import AppPageHeader from '../components/AppPageHeader.vue'
import StatusBadge from '../components/StatusBadge.vue'
import PageBody from '../components/PageBody.vue'
import ResourceList from '../components/list/ResourceList.vue'
//// Neoffice — every business account asked for, in one list; a link to them works from this page too
import NeoRequestList from '../components/neo/NeoRequestList.vue'
import { followTab } from '../components/neo/followTab'
import { SORT_CHOICES, orderCountLine } from '../components/customer/customerView'
import { useResourceList } from '../data/useResourceList'
import { b2bEnabled } from '../data/boot'
//// Neoffice — the Spent column of the customers list reads to the centime: 251.01 reads CHF251.01, never CHF251.
//// Upstream's `money` rounds to whole units. To remove when upstream's `money` keeps the cents of an amount that has some.
import { exactMoney as money, shortDate, wholesaleStatus } from '../data/format'
import { __ } from '../data/translation'
import { customerRoute } from '../ia/routes'

const TABS = [
  { label: __('All'), value: 'all' },
  { label: __('Repeat'), value: 'repeat' },
  { label: __('No orders yet'), value: 'no_orders', counted: true },
  { label: __('Wholesale'), value: 'b2b', wholesale: true },
  //// Neoffice — a visitor asks too, in a shop that sells to no business yet
  { label: __('Business account requests'), value: 'b2b_pending', counted: true, wholesale: true },
]

// What an empty tab says when nothing but the tab narrows the list.
const EMPTY_TABS = {
  repeat: { title: __('No repeat customers yet'), description: __('Customers with two or more paid orders show up here.') },
  //// Neoffice — who has not ordered on the website
  no_orders: { title: __('Every customer has ordered'), description: __('Customers who have not ordered on your website yet show up here.') },
  b2b: { title: __('No wholesale customers yet'), description: __('Approved wholesale customers show here.') },
  //// Neoffice — see above
  b2b_pending: { title: __('No request to answer'), description: __('What your visitors and your customers ask for shows here.') },
}

// Orders and Spent are figures the server works out per customer (customers.CUSTOMER_FILTER_FIELDS).
const FILTER_FIELDS = [
  //// Neoffice — the Wholesale page opens a customer group's customers here
  { fieldname: 'customer_group', label: __('Customer group'), fieldtype: 'Data' },
  { fieldname: 'city', label: __('City'), fieldtype: 'Data' },
  //// Neoffice — the count is of website orders
  { fieldname: 'orders', label: __('Website orders'), fieldtype: 'Int' },
  { fieldname: 'spent', label: __('Spent'), fieldtype: 'Currency' },
  { fieldname: 'creation', label: __('Customer since'), fieldtype: 'Date' },
]

const list = useResourceList({
  endpoint: 'customers.get_customers',
  rowsKey: 'customers',
  rowKey: 'id',
  tabs: (data) =>
    TABS.filter(({ value, wholesale }) => (data ? data.tabs.includes(value) : !wholesale || b2bEnabled.value)),
  emptyTabs: EMPTY_TABS,
  emptyMessages: {
    searchAll: (q) => __('No customers match "{0}"', [q]),
    searchInTab: (q, tabLabel) => __('No customers match "{0}" in {1}', [q, tabLabel]),
    filters: __('No customers match these filters'),
  },
  defaultSort: { key: 'since', direction: 'desc' },
  ascSortKeys: ['name'],
  quiet: true,
  filterFields: (data) =>
    FILTER_FIELDS.filter(({ fieldname }) => !data || data.filter_fields.includes(fieldname)),
  params: ({ tab, search, sort, page, pageSize, filters }) => ({
    tab,
    search: search || undefined,
    sort_by: sort.key,
    sort_order: sort.direction,
    start: (page - 1) * pageSize,
    page_length: pageSize,
    conditions: filters.length ? JSON.stringify(filters) : undefined,
  }),
})

const { request: customersRequest, tab, sort, filters, conditions, availableFilters } = list
followTab(tab) //// Neoffice — see its import

const availableSorts = computed(() =>
  SORT_CHOICES.filter(({ key }) => !customersRequest.data || customersRequest.data.sort_fields.includes(key)),
)
const canSeeCity = computed(() => availableFilters.value.some(({ fieldname }) => fieldname === 'city'))
const canSeeOrders = computed(() => availableSorts.value.some(({ key }) => key === 'orders'))
const canSeeSpend = computed(() => availableSorts.value.some(({ key }) => key === 'spent'))

watch(() => customersRequest.data, (data) => {
  if (!data) return
  if (!data.tabs.includes(tab.value)) tab.value = 'all'
  if (!data.sort_fields.includes(sort.value.key)) sort.value = { key: 'since', direction: 'desc' }
  const visibleFilters = filters.value.filter(([field]) => data.filter_fields.includes(field))
  if (visibleFilters.length !== filters.value.length) {
    conditions.value = parseFilters(availableFilters.value, visibleFilters)
    filters.value = visibleFilters
  }
})

// Hide badges that only repeat the active tab filter.
function wholesaleBadge(item) {
  if (item.b2b_status === 'Pending' && tab.value !== 'b2b_pending') return wholesaleStatus('Pending')
  if (item.b2b_status === 'Approved' && tab.value !== 'b2b') return wholesaleStatus('Approved')
  return null
}

function customerSubline(item) {
  return [item.company_name, item.email].filter(Boolean).join(' · ')
}

// Permission-gated columns drop out whole, so the grid tracks and skeleton follow the server.
const columns = computed(() => {
  const spend = canSeeSpend.value
  return [
    {
      key: 'customer',
      label: __('Customer'),
      width: { base: 'minmax(0,1fr)', sm: 'minmax(12rem,1fr)', xl: 'minmax(14rem,2fr)' },
      sortKey: 'name',
    },
    {
      key: 'city',
      label: __('City'),
      width: { lg: '8rem', xl: 'minmax(8rem,1fr)' },
      hideBelow: 'lg',
      hidden: !canSeeCity.value,
    },
    //// Neoffice — the count is of website orders (the column and its tooltip say so)
    {
      key: 'orders',
      label: __('Website orders'),
      //// Neoffice — wide enough for its longer title: at 5rem it read « Comma… » in French
      width: { base: 'auto', sm: '9rem' },
      hideBelow: spend ? 'sm' : undefined,
      align: 'end',
      sortKey: 'orders',
      //// Neoffice — the tooltip says website orders too
      tooltip: __('Website orders, cancelled ones left out'),
      hidden: !canSeeOrders.value,
    },
    {
      key: 'spent',
      label: __('Spent'),
      width: { base: 'auto', sm: '8rem' },
      align: 'end',
      sortKey: 'spent',
      tooltip: __('Payments received, less refunds. Unpaid orders are excluded.'),
      hidden: !spend,
    },
    {
      key: 'last_order',
      label: __('Last order'),
      width: 'minmax(7rem,1fr)',
      hideBelow: 'xl',
      sortKey: 'last_order',
      headerClass: 'ps-6',
      cellClass: 'ps-6',
      hidden: !canSeeOrders.value,
    },
    {
      key: 'since',
      label: __('Customer since'),
      width: { lg: '9rem', xl: 'minmax(9rem,1fr)' },
      hideBelow: 'lg',
      sortKey: 'since',
      headerClass: 'ps-6',
      cellClass: 'ps-6',
    },
  ]
})
</script>

<template>
  <!-- No header actions: a customer record is created the moment a shopper checks out
       (commera/core.py's _create_party_for_user), and there is no export endpoint. -->
  <!-- //// Neoffice — the customers of the website, not every customer of the ERP -->
  <AppPageHeader :title="__('Website customers')" />

  <PageBody>
    <!-- //// Neoffice — the requests are not all customers: their list draws its own rows -->
    <NeoRequestList v-if="tab === 'b2b_pending'" :list="list" />
    <!-- Min widths keep the ScrollArea from squeezing the figure and date tracks together. -->
    <!-- //// Neoffice — :empty-description below: an order or an account on the website puts a customer here -->
    <ResourceList
      v-else
      :list="list"
      :columns="columns"
      row-key="id"
      :row-route="(item) => customerRoute(item.id)"
      list-class="lg:min-w-[48rem] xl:min-w-[58rem]"
      :search-placeholder="__('Search customers')"
      filter-doctype="Customer"
      :sort-choices="availableSorts"
      empty-icon="lucide-users"
      :empty-title="__('No customers yet')"
      :empty-description="__('People who order or create an account on your website show up here.')"
      :search-all-label="__('Search all customers')"
    >
      <template #cell-customer="{ item }">
        <!-- No avatar: a customer has no photo, and an initial tells the merchant nothing. -->
        <div class="min-w-0">
          <div class="flex min-w-0 items-center gap-2">
            <p class="truncate text-base-medium text-ink-gray-8 rtl:text-right" dir="auto" :title="item.name">
              {{ item.name }}
            </p>
            <StatusBadge v-if="wholesaleBadge(item)" class="shrink-0" :status="wholesaleBadge(item)" />
          </div>
          <p v-if="customerSubline(item)" class="truncate text-sm text-ink-gray-6" dir="auto" :title="customerSubline(item)">
            {{ customerSubline(item) }}
          </p>
        </div>
      </template>

      <template #cell-city="{ item }">
        <span class="truncate text-base text-ink-gray-7" dir="auto">{{ item.city ?? '—' }}</span>
      </template>

      <template #cell-orders="{ item }">
        <span class="text-base text-ink-gray-7 tabular-nums">{{ item.orders }}</span>
      </template>

      <template #cell-spent="{ item }">
        <div class="w-full text-end">
          <p class="text-base text-ink-gray-8 tabular-nums">{{ money(item.spent) }}</p>
          <!-- On a phone the line under Spent says why ₹0 is ₹0, since Spent counts only money kept. -->
          <p class="text-sm text-ink-gray-6 tabular-nums sm:hidden">{{ orderCountLine(item) }}</p>
        </div>
      </template>

      <template #cell-last_order="{ item }">
        <span class="text-base text-ink-gray-7 tabular-nums">{{ item.last_order ? shortDate(item.last_order) : '—' }}</span>
      </template>

      <template #cell-since="{ item }">
        <span class="text-base text-ink-gray-6 tabular-nums">{{ shortDate(item.since) }}</span>
      </template>
    </ResourceList>
  </PageBody>
</template>
