<script setup>
import { computed, ref } from 'vue'
import { Button, ScrollArea, Switch } from 'frappe-ui' // //// Neoffice — no prompt window left
import { List, ListCell, ListHeader, ListHeaderCell, ListRow, ListRows } from 'frappe-ui/list'
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import Thumb from '../components/Thumb.vue'
import ResponsiveButton from '../components/ResponsiveButton.vue'
import EmptyState from '../components/EmptyState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import BulkBar from '../components/BulkBar.vue'
import SearchInput from '../components/SearchInput.vue'
import { useAdminRead } from '../data/api' // //// Neoffice
import ReceiveStockDialog from '../components/product/ReceiveStockDialog.vue' // //// Neoffice
import { stockTone } from '../data/format'
import { __ } from '../data/translation'
import { ia } from '../ia/store'

const lowOnly = ref(false)
const query = ref('')
const selecting = ref(false)
const selection = ref([])

function endSelecting() {
  selecting.value = false
  selection.value = []
}

// commera is single-warehouse (Bin, resolved server-side from Commera Settings) — the mock's
// per-row `locationId` never varied, and there is no pagination control in this frozen layout
// either, so one generous page stands in for it (same call as Attributes.vue/Collections.vue).
const inventoryRequest = useAdminRead('inventory.get_inventory', {
  params: () => ({
    availability: lowOnly.value ? 'low' : undefined,
    search: query.value || undefined,
    page_length: 500,
  }),
  refetch: true,
})

const rows = computed(() => inventoryRequest.data?.rows ?? [])

// "Clear the filters" is a lie on a store with nothing stocked yet, which is the
// state this list is most often first seen in.
const isFiltered = computed(() => lowOnly.value || Boolean(query.value))

// //// Neoffice — the supplier's columns, when the shop sells from several stocks.
const severalStocks = computed(() => Boolean(inventoryRequest.data?.several_stocks))
const columns = computed(() => [
  '1fr', '11rem', '6rem', '6rem', '7rem',
  ...(severalStocks.value ? ['9rem', '6rem', '6rem'] : []), //// Neoffice: the French header fits in 9rem
])

function availableStock(item) {
  return item.stock - item.committed
}

// //// Neoffice — the product page's window, with its supplier and costs; upstream asked one quantity
// //// and no cost in a prompt.
const receiveOpen = ref(false)
const receiveRows = ref([])

// //// Neoffice — the selected lines become the rows of the window.
function adjust() {
  receiveRows.value = rows.value
    .filter((item) => selection.value.includes(item.item_code))
    .map((item) => ({
      id: item.item_code,
      title: [item.product, item.option, item.size].filter(Boolean).join(' · '),
      onHand: item.stock,
    }))
  if (receiveRows.value.length) receiveOpen.value = true
}

// //// Neoffice — once the window has added the stock.
function received() {
  endSelecting()
  inventoryRequest.reload()
}
</script>

<template>
  <!-- //// Neoffice — only what the shop sells is listed -->
  <AppPageHeader :title="__('Website stock')">
    <template #actions>
      <!-- A real destination, so it stays reachable on a phone rather than dropping out. -->
      <ResponsiveButton :label="__('Adjustments')" icon="lucide-history" route="/inventory/adjustments" />
      <Button
        :label="__('Add stock')"
        icon-left="lucide-plus"
        variant="solid"
        theme="gray"
        @click="selecting = true"
      />
    </template>
  </AppPageHeader>

  <PageBody>
    <div class="flex flex-wrap items-center gap-3">
      <Switch v-model="lowOnly" :label="__('Low stock only')" size="sm" />
      <SearchInput v-model="query" class="min-w-0 flex-1 basis-40 max-sm:order-last max-sm:basis-full sm:ms-auto sm:w-56 sm:flex-none sm:basis-auto" :placeholder="__('Search SKU or product')" />
      <ResponsiveButton
        class="max-sm:ms-auto"
        :label="selecting ? __('Cancel selection') : __('Select')"
        icon="lucide-list-checks"
        :variant="selecting ? 'solid' : 'subtle'"
        theme="gray"
        @click="selecting ? endSelecting() : (selecting = true)"
      />
    </div>

    <BulkBar
      v-if="selecting"
      :count="selection.length"
      :selected-label="selection.length === 1 ? __('1 line selected') : __('{0} lines selected', [selection.length])"
      :empty-label="__('Select lines to act on them')"
      @done="endSelecting"
    >
      <Button :label="__('Adjust quantity')" @click="adjust" />
    </BulkBar>

    <ScrollArea orientation="horizontal" class="mt-3">
      <!-- //// Neoffice — three more columns with several stocks, so a wider table. -->
      <List
      v-model:selection="selection"
      :class="severalStocks ? 'min-w-[77rem]' : 'min-w-[56rem]'"
      :selectable="selecting"
      :row-height="Math.max(ia.density, 44)"
      :columns="columns /* //// Neoffice: see the three more columns */"
    >
      <ListHeader>
        <ListHeaderCell>{{ __('Product') }}</ListHeaderCell>
        <ListHeaderCell>{{ __('SKU') }}</ListHeaderCell>
        <ListHeaderCell>{{ __('Committed') }}</ListHeaderCell>
        <ListHeaderCell>{{ __('Available') }}</ListHeaderCell>
        <ListHeaderCell>{{ __('On hand') }}</ListHeaderCell>
        <!-- //// Neoffice — several stocks: at the supplier, on order, sellable online. -->
        <template v-if="severalStocks">
          <ListHeaderCell>{{ __('At supplier') }}</ListHeaderCell>
          <ListHeaderCell>{{ __('On order') }}</ListHeaderCell>
          <ListHeaderCell>{{ __('Sellable') }}</ListHeaderCell>
        </template>
      </ListHeader>
      <!-- `loading` flips on every param change and the request keeps the previous
           `data`, so guarding on it alone would blank a loaded table on each keystroke
           in the search box. The skeleton means first load only. -->
      <!-- //// Neoffice — one skeleton column per column shown. -->
      <ListSkeleton v-if="inventoryRequest.loading && !rows.length" :columns="columns.length" />
      <ListRows v-else :items="rows" row-key="item_code" v-slot="{ item }">
        <ListRow :value="item.item_code">
          <ListCell>
            <div class="flex min-w-0 items-center gap-2.5">
              <Thumb :image="item.image" size="size-7" />
              <div class="min-w-0">
                <p class="truncate text-base text-ink-gray-8">{{ item.product }}</p>
                <!-- The Available column sits off-screen in the horizontal scroller on a phone,
                     so the number this page exists for rides along on the variant line. It stays
                     on this line rather than a third one because --list-row-height is fixed. -->
                <p class="flex min-w-0 items-center text-sm text-ink-gray-5">
                  <span class="truncate">{{ item.option }} · {{ item.size }}</span>
                  <span
                    class="shrink-0 tabular-nums sm:hidden"
                    :class="stockTone(availableStock(item))"
                  >
                    &nbsp;· {{ __('{0} available', [availableStock(item)]) }}
                  </span>
                </p>
              </div>
            </div>
          </ListCell>
          <ListCell><span class="truncate text-base text-ink-gray-5">{{ item.item_code }}</span></ListCell>
          <ListCell><span class="text-base text-ink-gray-5 tabular-nums">{{ item.committed }}</span></ListCell>
          <ListCell>
            <span class="text-base tabular-nums" :class="stockTone(availableStock(item))">
              {{ availableStock(item) }}
            </span>
          </ListCell>
          <ListCell><span class="text-base text-ink-gray-8 tabular-nums">{{ item.stock }}</span></ListCell>
          <!-- //// Neoffice — the same three columns as the header. -->
          <template v-if="severalStocks">
            <ListCell><span class="text-base text-ink-gray-8 tabular-nums">{{ item.at_supplier ?? '—' }}</span></ListCell>
            <ListCell><span class="text-base text-ink-gray-5 tabular-nums">{{ item.on_order }}</span></ListCell>
            <ListCell><span class="text-base text-ink-gray-8 tabular-nums">{{ item.sellable ?? '—' }}</span></ListCell>
          </template>
        </ListRow>
      </ListRows>
    </List>
    </ScrollArea>

    <EmptyState
      v-if="!inventoryRequest.loading && !rows.length"
      icon="lucide-boxes"
      :title="__('No stock yet')"
      :filtered="isFiltered"
      :filtered-title="__('Nothing matches')"
    />
    <!-- //// Neoffice — see adjust() -->
    <ReceiveStockDialog v-model:open="receiveOpen" :rows="receiveRows" @received="received" />
  </PageBody>
</template>

