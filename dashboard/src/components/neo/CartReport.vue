<!-- //// Neoffice — added file (no upstream equivalent). The carts of a period: created, ordered, not converted.
     Visits do not say their shop, carts do: it is chosen here (commera.api.admin.shop_reports.get_cart_report). -->
<script setup>
import { computed } from 'vue'
import { Button, Skeleton } from 'frappe-ui'
import { BarChart } from 'frappe-ui/charts'
import { List, ListCell, ListHeader, ListHeaderCell, ListRow, ListRows } from 'frappe-ui/list'
import EmptyState from '../EmptyState.vue'
import ShopFilter from './ShopFilter.vue'
import { useAdminRead } from '../../data/api'
import { hasValues, reportParams } from '../../data/analytics'
import { errorMessage } from '../../data/errors'
import { count, money, shortDate } from '../../data/format'
import { severalShops } from '../../data/shops'
import { ia } from '../../ia/store'
import { useIsMobile } from '../../utils/useIsMobile'
import { __ } from '../../data/translation'

const props = defineProps({ range: { type: String, required: true } })
const shop = defineModel('shop', { type: String, default: '' })

const request = useAdminRead('shop_reports.get_cart_report', {
  params: () => ({ ...reportParams(props.range), ...(shop.value && { website_profile: shop.value }) }),
  refetch: true,
})

// The figures above the chart carry the colour of each series: its own legend is hidden.
const SERIES = {
  ordered: { label: __('Ordered', null, 'Carts') },
  left: { label: __('Not converted', null, 'Carts') },
}

// A failed read is not a period without carts: it says so, with a retry, in place of zeros.
const failed = computed(() => Boolean(request.error) && !request.data)
const waiting = computed(() => request.loading && !request.data)
const series = computed(() => request.data?.series ?? [])
const biggest = computed(() => (request.data?.biggest_left ?? []).map((cart, index) => ({ ...cart, key: String(index) })))

const isMobile = useIsMobile()
// A phone keeps the shopper and the amount: the articles go under the first, the day under the second.
const columns = computed(() => (isMobile.value ? ['minmax(0,1fr)', 'auto'] : ['minmax(8rem,12rem)', 'minmax(0,1fr)', '8rem', '7rem']))
const rowHeight = computed(() => Math.max(ia.density, isMobile.value ? 56 : 44))

// « 12 × Glass, Carafe and 2 more »: the first articles, and how many others the cart holds.
function contentsOf({ items, more }) {
  const named = items.map(({ title, qty }) => (qty > 1 ? `${count(qty)} × ${title}` : title)).join(', ')
  if (!more) return named
  return more === 1 ? __('{0} and 1 more', [named]) : __('{0} and {1} more', [named, count(more)])
}

const figures = computed(() => {
  const { created, ordered, left } = request.data ?? {}
  const share = (part) => __('{0}% of the carts', [Math.round((part.count / created.count) * 100)])
  return [
    { label: __('Created', null, 'Carts'), stat: created },
    { label: __('Ordered', null, 'Carts'), stat: ordered, swatch: 'bg-[--chart-categorical-1]', note: share },
    { label: __('Not converted', null, 'Carts'), stat: left, swatch: 'bg-[--chart-categorical-2]', note: share },
  ].map(({ stat, note, ...figure }) => ({
    ...figure,
    value: count(stat?.count),
    detail: [money(stat?.amount ?? 0), ...(note && created?.count ? [note(stat)] : [])].join(' · '),
  }))
})
</script>

<template>
  <section class="rounded-5 border border-outline-gray-1 p-4">
    <div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
      <div class="min-w-0">
        <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Carts') }}</h2>
        <p class="mt-1 text-sm text-ink-gray-5">
          {{ __('A cart counts once, on the day it was created, even if the shopper comes back.') }}
          {{ __('Amounts are those of the articles, without delivery.') }}
        </p>
      </div>
      <ShopFilter v-if="severalShops || shop" v-model="shop" />
    </div>

    <EmptyState
      v-if="failed"
      compact
      icon="lucide-triangle-alert"
      :title="__('The carts could not be loaded')"
      :description="errorMessage(request.error)"
    >
      <Button :label="__('Try again')" variant="subtle" theme="gray" :loading="request.loading" @click="request.reload()" />
    </EmptyState>
    <dl v-else class="mt-3 grid rounded-5 border border-outline-gray-1 max-sm:divide-y sm:grid-cols-3 sm:divide-x sm:rtl:divide-x-reverse divide-outline-gray-2">
      <div v-for="figure in figures" :key="figure.label" class="px-4 py-3.5">
        <dt class="flex items-center gap-2 text-sm text-ink-gray-5">
          <span v-if="figure.swatch" class="size-2.5 shrink-0 rounded-[3px]" :class="figure.swatch" aria-hidden="true" />
          {{ figure.label }}
        </dt>
        <template v-if="waiting">
          <dd class="mt-1"><Skeleton class="h-7 w-20 rounded-4" /></dd>
          <dd class="mt-1"><Skeleton class="h-4 w-28 rounded-4" /></dd>
        </template>
        <template v-else>
          <dd class="mt-1 text-2xl text-ink-gray-9 tabular-nums">{{ figure.value }}</dd>
          <dd class="mt-1 text-sm text-ink-gray-6 tabular-nums">{{ figure.detail }}</dd>
        </template>
      </div>
    </dl>

    <Skeleton v-if="waiting" class="mt-5 h-64 w-full rounded-4" />
    <EmptyState
      v-else-if="!failed && !hasValues(series, 'ordered', 'left')"
      class="h-64"
      compact
      icon="lucide-shopping-cart"
      :title="__('No cart in this period')"
      :description="__('Try a wider date range.')"
    />
    <div v-else-if="!failed" class="mt-5 h-64 [&_[data-slot=chart-legend]]:hidden">
      <BarChart
        :data="series"
        x="label"
        :y="['ordered', 'left']"
        :series-config="SERIES"
        stacked
        palette="categorical"
      />
    </div>

    <template v-if="biggest.length">
      <h3 class="mt-5 text-base-medium text-ink-gray-8">{{ __('The biggest carts not converted') }}</h3>
      <List class="-mx-2 mt-1" :columns="columns" :row-height="rowHeight" :aria-label="__('The biggest carts not converted')">
        <ListHeader>
          <ListHeaderCell>{{ __('Shopper') }}</ListHeaderCell>
          <ListHeaderCell v-if="!isMobile">{{ __('In the cart') }}</ListHeaderCell>
          <ListHeaderCell v-if="!isMobile">{{ __('Last activity') }}</ListHeaderCell>
          <ListHeaderCell class="justify-end">{{ __('Amount') }}</ListHeaderCell>
        </ListHeader>
        <ListRows :items="biggest" row-key="key" v-slot="{ item }">
          <ListRow :value="item.key">
            <ListCell>
              <span class="min-w-0">
                <span class="block truncate text-base text-ink-gray-8">{{ item.buyer || __('Visitor') }}</span>
                <span v-if="isMobile" class="block truncate text-sm text-ink-gray-6">{{ contentsOf(item) }}</span>
              </span>
            </ListCell>
            <ListCell v-if="!isMobile">
              <span class="truncate text-base text-ink-gray-7" :title="contentsOf(item)">{{ contentsOf(item) }}</span>
            </ListCell>
            <ListCell v-if="!isMobile"><span class="text-base text-ink-gray-6">{{ shortDate(item.last_activity_on) }}</span></ListCell>
            <ListCell class="justify-end">
              <span class="text-end">
                <span class="block text-base text-ink-gray-8 tabular-nums">{{ money(item.amount) }}</span>
                <span v-if="isMobile" class="block text-sm text-ink-gray-6">{{ shortDate(item.last_activity_on) }}</span>
              </span>
            </ListCell>
          </ListRow>
        </ListRows>
      </List>
    </template>
  </section>
</template>
