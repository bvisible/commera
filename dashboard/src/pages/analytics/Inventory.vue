<script setup>
//// Neoffice — added file (no upstream equivalent): upstream dropped its stock report, our merchants keep theirs
import { computed } from 'vue'
import { Badge, Button, ScrollArea, Skeleton } from 'frappe-ui'
import { BarChart, LineChart } from 'frappe-ui/charts'
import { List, ListCell, ListHeader, ListHeaderCell, ListRow, ListRows } from 'frappe-ui/list'
import ReportHeader from '../../components/ReportHeader.vue'
import ReportStats from '../../components/ReportStats.vue'
import PageBody from '../../components/PageBody.vue'
import EmptyState from '../../components/EmptyState.vue'
import ListSkeleton from '../../components/ListSkeleton.vue'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors' //// Neoffice — the failed read, see the template
import { hasValues, reportParams, REPORT_RANGES } from '../../data/analytics'
import { chartFigure, compactMoney, count, money } from '../../data/format' //// Neoffice — chartFigure
import { __ } from '../../data/translation'
import { ia } from '../../ia/store'

import { useListQuery } from '../../utils/useListQuery'

const { range } = useListQuery({ range: 'Last 12 months', compare: true })
if (!Object.hasOwn(REPORT_RANGES, range.value)) range.value = 'Last 12 months'

const reportRequest = useAdminRead('analytics.get_inventory_report', {
  params: () => reportParams(range.value),
  refetch: true,
})

const report = computed(() => reportRequest.data)
const stockValueByMonth = computed(() => report.value?.stock_value_by_month ?? [])
const velocity = computed(() => report.value?.velocity ?? [])
const deadStock = computed(() => report.value?.dead_stock ?? [])

// This report carries no "previous period" comparison for stock levels — a snapshot ("what's on
// the shelf right now") has no natural prior-window baseline the way a revenue total does, so the
// compare toggle simply has nothing to show for these four tiles.
const daysOfCover = (days) => chartFigure(days, Number.isInteger(days) ? 0 : 1)  //// Neoffice

const stats = computed(() => {
  const stat = report.value?.stats ?? {}
  return [
    //// Neoffice — both values are priced at the selling price, not at cost
    { label: __('Stock value at selling price'), value: compactMoney(stat.stock_value?.value ?? 0), delta: null, up: true },
    { label: __('Units on hand'), value: count(stat.units_on_hand?.value), delta: null, up: true },
    {
      label: __('Days of cover'),
      //// Neoffice — with the site's separators, like the units beside it: upstream writes 4404.3 next to 3'083
      value: stat.days_of_cover?.value != null ? daysOfCover(stat.days_of_cover.value) : '—',
      delta: null,
      up: true,
    },
    //// Neoffice — priced at the selling price, not at cost
    { label: __('Dead stock at selling price'), value: compactMoney(stat.dead_stock_value?.value ?? 0), delta: null, up: false },
  ]
})

// Both velocity panels read the same series, but they measure different things — a sell-through of
// zero is "nothing has sold", a cover of zero is "there is no pace to project from" — so each says
// why its own bars are missing.
const noSellThroughState = {
  icon: 'lucide-chart-column',
  title: __('No movement yet'),
  description: __('Stock movement appears once products start selling.'),
}
const noCoverState = {
  icon: 'lucide-timer',
  title: __('No sales pace yet'),
  description: __('Days of cover needs recent sales to project from.'),
}
</script>

<template>
  <!-- //// Neoffice — the report covers what the website sells, and counts every sale -->
  <ReportHeader :title="__('Website stock')" v-model:range="range" :can-compare="false" />

  <PageBody width="narrow">
    <!-- //// Neoffice — the title and the line under it say the figures are the website's -->
    <div>
      <h1 class="text-2xl text-ink-gray-9">{{ __('Website stock') }}</h1>
      <p class="mt-1 text-p-base text-ink-gray-6">
        {{ __('Stock today · Sales over 30 days · Stock chart {0}', [reportRequest.data?.period?.label ?? __(range)]) }}
      </p>
    </div>

    <!-- //// Neoffice — a failed read is not an empty shelf: it says so, with a retry, as upstream's own reports now do
         (this page is no longer in their tree). -->
    <EmptyState
      v-if="reportRequest.error && !report"
      class="mt-6"
      icon="lucide-triangle-alert"
      :title="__('The stock report could not be loaded')"
      :description="errorMessage(reportRequest.error)"
    >
      <Button :label="__('Try again')" variant="subtle" theme="gray" :loading="reportRequest.loading" @click="reportRequest.reload()" />
    </EmptyState>

    <template v-else>
      <ReportStats
        class="mt-5"
        :stats="stats"
        :compare="false"
        :loading="reportRequest.loading && !report"
      />

      <!-- The skeleton, the empty state and the plot share one height, so a card keeps its size while it
           loads and when a new range empties it or fills it. -->
      <section class="mt-6 rounded-5 border border-outline-gray-1 p-4">
        <!-- //// Neoffice — priced at the selling price -->
        <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Stock value at selling price over time') }}</h2>
        <Skeleton v-if="reportRequest.loading && !stockValueByMonth.length" class="h-72 w-full rounded-4" />
        <EmptyState
          v-else-if="!hasValues(stockValueByMonth, 'value')"
          class="h-72"
          compact
          icon="lucide-chart-line"
          :title="__('No stock history yet')"
          :description="__('Stock value appears once stock is added or sold.')"
        />
        <div v-else class="h-72">
          <LineChart :data="stockValueByMonth" x="label" :y="['value']" palette="categorical" />
        </div>
      </section>

      <div class="mt-6 grid gap-6 lg:grid-cols-2">
        <section class="rounded-5 border border-outline-gray-1 p-4">
          <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Sell-through rate') }}</h2>
          <!-- //// Neoffice — till and desk sales count too -->
          <p class="mt-1 text-sm text-ink-gray-5">{{ __("Units sold in the last 30 days, on every channel, against what's on the shelf.") }}</p>
          <Skeleton v-if="reportRequest.loading && !velocity.length" class="h-64 w-full rounded-4" />
          <EmptyState v-else-if="!hasValues(velocity, 'rate')" class="h-64" compact v-bind="noSellThroughState" />
          <div v-else class="h-64">
            <BarChart :data="velocity" x="product" :y="['rate']" />
          </div>
        </section>
        <section class="rounded-5 border border-outline-gray-1 p-4">
          <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Days of cover') }}</h2>
          <p class="mt-1 text-sm text-ink-gray-5">{{ __("How long today's stock lasts at the last 30 days' pace.") }}</p>
          <Skeleton v-if="reportRequest.loading && !velocity.length" class="h-64 w-full rounded-4" />
          <EmptyState v-else-if="!hasValues(velocity, 'days')" class="h-64" compact v-bind="noCoverState" />
          <div v-else class="h-64">
            <BarChart :data="velocity" x="product" :y="['days']" />
          </div>
        </section>
      </div>

      <section class="mt-6 rounded-5 border border-outline-gray-1">
        <div class="flex items-center justify-between px-4 py-3">
          <div>
            <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Dead stock') }}</h2>
            <!-- //// Neoffice — till and desk sales count too -->
            <p class="mt-1 text-sm text-ink-gray-5">{{ __('Website products not sold on any channel in the last 30 days.') }}</p>
          </div>
          <Button :label="__('Open inventory')" icon-right="lucide-arrow-right rtl:-scale-x-100" route="/inventory" />
        </div>
        <ScrollArea orientation="horizontal" viewport-class="px-2 pb-2">
          <List
            class="min-w-[46rem]"
            :columns="['minmax(0,1fr)', '10rem', '6rem', '8rem', '8rem']"
            :row-height="Math.max(ia.density, 44)"
          >
            <ListHeader>
              <ListHeaderCell>{{ __('Product') }}</ListHeaderCell>
              <ListHeaderCell>{{ __('Variant') }}</ListHeaderCell>
              <ListHeaderCell>{{ __('On hand') }}</ListHeaderCell>
              <ListHeaderCell>{{ __('Last sold') }}</ListHeaderCell>
              <!-- //// Neoffice — priced at the selling price, not at cost -->
              <ListHeaderCell>{{ __('Value at selling price') }}</ListHeaderCell>
            </ListHeader>
            <ListSkeleton v-if="reportRequest.loading && !deadStock.length" :columns="5" />
            <ListRows v-else :items="deadStock" row-key="sku" v-slot="{ item }">
              <ListRow :value="item.sku">
                <ListCell><span class="truncate text-base text-ink-gray-8">{{ item.product }}</span></ListCell>
                <ListCell><span class="truncate text-base text-ink-gray-6">{{ item.variant }}</span></ListCell>
                <ListCell><span class="text-base text-ink-gray-6 tabular-nums">{{ item.stock }}</span></ListCell>
                <ListCell>
                  <Badge
                    :label="item.last_sold_days != null ? __('{0} days ago', [item.last_sold_days]) : __('Never sold')"
                    theme="amber"
                    variant="subtle"
                  />
                </ListCell>
                <ListCell><span class="text-base text-ink-gray-7 tabular-nums">{{ money(item.value) }}</span></ListCell>
              </ListRow>
            </ListRows>
          </List>
          <!-- An empty dead-stock table is the good outcome, so this state congratulates rather
               than apologises — do not reword it into a generic "no data". -->
          <EmptyState
            v-if="!reportRequest.loading && !deadStock.length"
            compact
            icon="lucide-circle-check"
            :title="__('Nothing is sitting still')"
            :description="__('Every product has sold in this period.')"
          />
        </ScrollArea>
      </section>
    </template>
  </PageBody>
</template>
