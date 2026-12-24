<!-- //// Neoffice — added file (no upstream equivalent).
     What sold best over the report's period, one row per product, by amount or by quantity (commera.api.admin.shop_reports.get_best_sellers). -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, TabButtons } from 'frappe-ui'
import { List, ListCell, ListHeader, ListHeaderCell, ListRow, ListRows } from 'frappe-ui/list'
import EmptyState from '../EmptyState.vue'
import ListSkeleton from '../ListSkeleton.vue'
import Thumb from '../Thumb.vue'
import { useAdminRead } from '../../data/api'
import { reportParams } from '../../data/analytics'
import { errorMessage } from '../../data/errors'
import { changeSince } from '../../data/neoAnalytics'
import { count, money } from '../../data/format'
import { productRoute } from '../../ia/routes'
import { useIsMobile } from '../../utils/useIsMobile'
import { __ } from '../../data/translation'

const props = defineProps({
  range: { type: String, required: true },
  // '' is every shop.
  shop: { type: String, default: '' },
})

const SHORT = 5
// The server's own limit (analytics/best_sellers.py MAX_ROWS).
const LONG = 100

const sortBy = ref('revenue')
const limit = ref(SHORT)
watch(() => [props.range, props.shop], () => (limit.value = SHORT))

const request = useAdminRead('shop_reports.get_best_sellers', {
  params: () => ({
    ...reportParams(props.range),
    sort_by: sortBy.value,
    limit: limit.value,
    ...(props.shop && { website_profile: props.shop }),
  }),
  refetch: true,
})

const products = computed(() => request.data?.products ?? [])
const total = computed(() => request.data?.total ?? 0)
const rows = computed(() =>
  products.value.map((product) => ({ ...product, change: changeSince(product[sortBy.value]) })),
)
const isMobile = useIsMobile()
// A phone keeps the product and its amount: the units go under the first, the change under the second.
const columns = computed(() => (isMobile.value ? ['minmax(0,1fr)', 'auto'] : ['minmax(0,1fr)', '5rem', '8rem', '9rem']))
const unitCount = (units) => (units === 1 ? __('1 unit') : __('{0} units', [count(units)]))
const changeLabel = (change) => `${change < 0 ? '−' : '+'}${count(Math.abs(change))}%`
const toneOf = (change) => (change < 0 ? 'text-ink-red-6' : 'text-ink-green-6')
// A failed read is not an empty period: it says so, with a retry.
const failed = computed(() => Boolean(request.error) && !request.data)
const canUnfold = computed(() => limit.value === SHORT && total.value > SHORT)
const unfoldLabel = computed(() =>
  total.value > LONG ? __('See the {0} best sellers', [LONG]) : __('See the {0} products sold', [total.value]),
)
</script>

<template>
  <section class="rounded-5 border border-outline-gray-1">
    <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 pt-3">
      <div class="min-w-0">
        <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Best sellers') }}</h2>
        <p class="mt-1 text-sm text-ink-gray-5">{{ __('Discounts taken off, before VAT and delivery.') }}</p>
      </div>
      <TabButtons
        v-model="sortBy"
        size="sm"
        :options="[
          { label: __('By amount'), value: 'revenue' },
          { label: __('By quantity'), value: 'units' },
        ]"
        :aria-label="__('Rank the products')"
      />
    </div>
    <EmptyState
      v-if="failed"
      compact
      icon="lucide-triangle-alert"
      :title="__('The best sellers could not be loaded')"
      :description="errorMessage(request.error)"
    >
      <Button :label="__('Try again')" variant="subtle" theme="gray" :loading="request.loading" @click="request.reload()" />
    </EmptyState>
    <div v-else class="p-2">
      <List :columns="columns" :row-height="56" :aria-label="__('Best sellers')">
        <ListHeader>
          <ListHeaderCell>{{ __('Product') }}</ListHeaderCell>
          <ListHeaderCell v-if="!isMobile" class="justify-end">{{ __('Units') }}</ListHeaderCell>
          <ListHeaderCell class="justify-end">{{ __('Revenue') }}</ListHeaderCell>
          <ListHeaderCell v-if="!isMobile" class="justify-end">{{ __('vs. previous period') }}</ListHeaderCell>
        </ListHeader>
        <ListSkeleton v-if="request.loading && !request.data" :columns="columns.length" thumb="size-9" />
        <ListRows v-else :items="rows" row-key="product" v-slot="{ item }">
          <ListRow :value="item.product" :route="item.has_page ? productRoute(item.product) : undefined">
            <ListCell>
              <span class="flex min-w-0 items-center gap-3">
                <Thumb :image="item.image" :name="item.title" size="size-9" />
                <span class="min-w-0">
                  <span class="block truncate text-base text-ink-gray-8" :title="item.title">{{ item.title }}</span>
                  <span v-if="isMobile" class="block text-sm text-ink-gray-6 tabular-nums">{{ unitCount(item.units.value) }}</span>
                </span>
              </span>
            </ListCell>
            <ListCell v-if="!isMobile" class="justify-end">
              <span class="text-base text-ink-gray-7 tabular-nums">{{ count(item.units.value) }}</span>
            </ListCell>
            <ListCell class="justify-end">
              <span class="text-end">
                <span class="block text-base text-ink-gray-8 tabular-nums">{{ money(item.revenue.value) }}</span>
                <span
                  v-if="isMobile && item.change !== null"
                  class="block text-sm tabular-nums"
                  :class="toneOf(item.change)"
                >{{ changeLabel(item.change) }}</span>
              </span>
            </ListCell>
            <ListCell v-if="!isMobile" class="justify-end">
              <span
                v-if="item.change !== null"
                class="text-base tabular-nums"
                :class="toneOf(item.change)"
              >{{ changeLabel(item.change) }}</span>
              <span v-else class="text-base text-ink-gray-5" :title="__('Not sold in the previous period')">—</span>
            </ListCell>
          </ListRow>
        </ListRows>
      </List>
    </div>
    <EmptyState
      v-if="!request.loading && !request.error && !products.length"
      compact
      icon="lucide-package"
      :title="__('Nothing sold in this period')"
      :description="__('Try a wider date range.')"
    />
    <div v-if="canUnfold" class="border-t border-outline-gray-1 px-2 py-1.5">
      <Button variant="ghost" :label="unfoldLabel" :loading="request.loading" @click="limit = LONG" />
    </div>
  </section>
</template>
