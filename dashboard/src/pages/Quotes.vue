<script setup>
import { Badge, Button } from 'frappe-ui' // //// Neoffice — Badge: « New contact »
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import ResourceList from '../components/list/ResourceList.vue'
import ResponsiveButton from '../components/ResponsiveButton.vue'
import StatusBadge from '../components/StatusBadge.vue'
//// Neoffice — upstream reads b2bEnabled and b2bQuotesEnabled here: the list says whether requests are open
import { useResourceList } from '../data/useResourceList'
import { count, label, moneyIn, quoteDisplayId, quoteStatusKey, shortDate } from '../data/format'
import { __ } from '../data/translation'
import { quoteRoute } from '../ia/routes'
import { openSettings } from '../ia/settings'
import { ia } from '../ia/store'

const TABS = [
  { label: __('All'), value: 'all' },
  { label: __('Requested'), value: 'requested', counted: true },
  { label: __('Quoted'), value: 'quoted', counted: true },
  { label: __('Accepted'), value: 'accepted' },
  { label: __('Closed'), value: 'closed' },
]

const EMPTY_TABS = {
  requested: {
    title: __('No open quote requests'),
    description: __('New requests appear here.'), // //// Neoffice — any buyer asks, not a wholesale one alone
  },
  quoted: {
    title: __('No quotes waiting on buyers'),
    description: __('Sent quotes awaiting payment appear here.'),
  },
  accepted: {
    title: __('No accepted quotes yet'),
    description: __('Orders placed from quotes appear here.'),
  },
  closed: {
    title: __('No closed quotes'),
    description: __('Declined, expired, and replaced quotes appear here.'),
  },
}

const SORT_CHOICES = [
  { key: 'default', direction: 'desc', label: __('Priority') },
  { key: 'date', direction: 'desc', label: __('Newest') },
  { key: 'buyer', direction: 'asc', label: __('Buyer, A to Z') },
  { key: 'total', direction: 'desc', label: __('Total, high to low') },
  { key: 'units', direction: 'desc', label: __('Most units') },
  { key: 'valid_till', direction: 'asc', label: __('Expiring soonest') },
]

// quotes.effective_quote_status values; the Filter shows the badge words and sends these back.
const QUOTE_STATUSES = ['Requested', 'Quoted', 'Accepted', 'Declined', 'Superseded', 'Expired']
const statusLabel = (status) => label(quoteStatusKey(status))
const STATUS_VALUES = Object.fromEntries(QUOTE_STATUSES.map((status) => [statusLabel(status), status]))

const FILTER_FIELDS = [
  { fieldname: 'date', label: __('Date'), fieldtype: 'Date' },
  { fieldname: 'grand_total', label: __('Total'), fieldtype: 'Currency' },
  { fieldname: 'status', label: __('Status'), fieldtype: 'Select', options: QUOTE_STATUSES.map(statusLabel).join('\n') },
]

function toServerConditions(filters) {
  return filters.map(([fieldname, operator, value]) => {
    if (fieldname !== 'status' || operator === 'is') return [fieldname, operator, value]
    const toValue = (text) => STATUS_VALUES[text] ?? text
    return [fieldname, operator, Array.isArray(value) ? value.map(toValue) : toValue(value)]
  })
}

// Below sm the buyer and status stack under the quote; Units and Valid until join from lg.
const columns = [
  { key: 'quote', label: __('Quote'), width: { base: 'minmax(0,1fr)', sm: '8rem' }, sortKey: 'date' },
  {
    key: 'buyer',
    label: __('Buyer'),
    width: { sm: 'minmax(10rem,1fr)', lg: 'minmax(12rem,1fr)' },
    hideBelow: 'sm',
    sortKey: 'buyer',
  },
  { key: 'status', label: __('Status'), width: '6.5rem', hideBelow: 'sm' },
  { key: 'units', label: __('Units'), width: '6rem', hideBelow: 'lg', align: 'end', sortKey: 'units' },
  {
    key: 'valid_till',
    label: __('Valid until'),
    width: '7.5rem',
    hideBelow: 'lg',
    headerClass: 'lg:ps-4',
    cellClass: 'lg:ps-4',
    sortKey: 'valid_till',
  },
  { key: 'total', label: __('Total'), width: { base: 'auto', sm: '8rem' }, align: 'end', sortKey: 'total' },
]

const list = useResourceList({
  endpoint: 'b2b.get_quotes',
  rowsKey: 'quotes',
  rowKey: 'name',
  tabs: TABS,
  emptyTabs: EMPTY_TABS,
  emptyMessages: { searchAll: (q) => __('No quotes match "{0}"', [q]) },
  defaultSort: { key: 'default', direction: 'desc' },
  ascSortKeys: ['buyer', 'valid_till'],
  filterFields: FILTER_FIELDS,
  quiet: true,
  params: ({ tab, search, sort, page, pageSize, filters }) => ({
    status: tab === 'all' ? undefined : tab,
    search: search || undefined,
    sort_by: sort.key,
    sort_order: sort.direction,
    conditions: filters.length ? JSON.stringify(toServerConditions(filters)) : undefined,
    start: (page - 1) * pageSize,
    page_length: pageSize,
  }),
})

//// Neoffice — the person behind the company, else their address: the same name twice says nothing.
function secondLine(item) {
  return [item.contact, item.customer_name].find((name) => name && name !== item.company_name) ?? ''
}

function unitCount(value) {
  return value === 1 ? __('1 unit') : __('{0} units', [count(value)])
}
</script>

<template>
  <AppPageHeader :title="__('Quotes')">
    <template #actions>
      <!-- //// Neoffice — the quotes have their own settings, in the checkout flow; upstream opens those of the wholesale buyers. -->
      <ResponsiveButton
        :label="__('Quote settings')"
        icon="lucide-sliders-horizontal"
        variant="subtle"
        theme="gray"
        @click="openSettings('checkout')"
      />
    </template>
  </AppPageHeader>

  <PageBody>
    <!-- Min widths keep the 1fr buyer track from collapsing under the fixed columns. -->
    <!-- //// Neoffice — the sentence of an empty list: any buyer asks now -->
    <ResourceList
      :empty-description="__('Buyers ask for a quote from their cart, or from a product whose price is on request.')"
      :list="list"
      :columns="columns"
      :row-route="(item) => quoteRoute(item.name)"
      :row-height="Math.max(ia.density, 52)"
      list-class="sm:min-w-[38rem] lg:min-w-[52rem]"
      :search-placeholder="__('Search quotes')"
      filter-doctype="Quotation"
      :sort-choices="SORT_CHOICES"
      empty-icon="lucide-file-text"
      :empty-title="__('No quotes yet')"
      :search-all-label="__('View all quotes')"
      :error-title="__('Quotes could not be loaded')"
    >
      <template #banner>
        <!-- //// Neoffice — the setting is one for every buyer (b2b/quote_settings.py) -->
        <div
          v-if="list.request.data?.requests_open === false"
          class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-5 border border-outline-gray-2 bg-surface-gray-1 px-4 py-3"
        >
          <div class="min-w-0">
            <p class="text-base-medium text-ink-gray-8">
              <!-- //// Neoffice — upstream: B2B quotes -->
              {{ __('Quote requests are off') }}
            </p>
            <p class="text-sm text-ink-gray-6">
              <!-- //// Neoffice — closing the requests leaves the quotes already given open: they are still paid -->
              {{ __("Buyers can't request quotes.") }}
            </p>
          </div>
          <!-- //// Neoffice — the setting is in the checkout's settings -->
          <Button :label="__('Open settings')" variant="subtle" theme="gray" @click="openSettings('checkout')" />
        </div>
      </template>

      <template #cell-quote="{ item }">
        <div class="min-w-0">
          <div class="flex items-center gap-2">
            <p class="truncate text-base-medium tabular-nums text-ink-gray-8">{{ quoteDisplayId(item.name) }}</p>
            <StatusBadge class="shrink-0 sm:hidden" :status="quoteStatusKey(item.status)" />
          </div>
          <p class="truncate text-sm tabular-nums text-ink-gray-6 max-sm:hidden">{{ shortDate(item.date) }}</p>
          <p class="truncate text-sm text-ink-gray-6 sm:hidden" dir="auto">
            {{ item.company_name }}<template v-if="item.po_no"> · {{ item.po_no }}</template>
          </p>
        </div>
      </template>

      <template #cell-buyer="{ item }">
        <div class="min-w-0">
          <!-- //// Neoffice — somebody the ERP does not know yet, and who wrote under the name of the company -->
          <div class="flex min-w-0 items-center gap-2">
            <p class="truncate text-base-medium text-ink-gray-8" dir="auto" :title="item.company_name">
              {{ item.company_name }}
            </p>
            <Badge v-if="item.is_new" class="shrink-0" :label="__('New contact')" theme="blue" variant="subtle" />
          </div>
          <p class="truncate text-sm text-ink-gray-6" dir="auto">
            <!-- //// Neoffice — see above -->
            {{ secondLine(item) }}<template v-if="item.po_no"> · {{ item.po_no }}</template>
          </p>
        </div>
      </template>

      <template #cell-status="{ item }">
        <StatusBadge :status="quoteStatusKey(item.status)" />
      </template>

      <template #cell-units="{ item }">
        <span class="text-base tabular-nums text-ink-gray-7">{{ unitCount(item.unit_count) }}</span>
      </template>

      <template #cell-valid_till="{ item }">
        <span class="text-base tabular-nums text-ink-gray-7">
          {{ item.status === 'Quoted' && item.valid_till ? shortDate(item.valid_till) : '—' }}
        </span>
      </template>

      <template #cell-total="{ item }">
        <div class="w-full text-end">
          <!-- //// Neoffice — no total while a price is still to give -->
          <p v-if="item.needs_price" class="text-base text-ink-gray-7">{{ __('Price to give') }}</p>
          <p v-else class="text-base-medium tabular-nums text-ink-gray-8">
            <span v-if="item.status === 'Requested'" class="me-1 text-sm font-normal text-ink-gray-6">{{ __('Est.') }}</span>{{ moneyIn(item.grand_total, item.currency) }}
          </p>
          <p class="text-sm tabular-nums text-ink-gray-6 sm:hidden">{{ unitCount(item.unit_count) }}</p>
        </div>
      </template>
    </ResourceList>
  </PageBody>
</template>
