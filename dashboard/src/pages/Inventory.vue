<script setup>
import { computed, ref } from 'vue' // //// Neoffice — ref: the window that receives the stock
import { Button, toast } from 'frappe-ui' // //// Neoffice — no prompt window left (upstream's `dialog`)
import { ListCell, ListRow } from 'frappe-ui/list'
import AppPageHeader from '../components/AppPageHeader.vue'
import EditableValue from '../components/EditableValue.vue'
import PageBody from '../components/PageBody.vue'
import ResourceList from '../components/list/ResourceList.vue'
import ResponsiveButton from '../components/ResponsiveButton.vue'
import Thumb from '../components/Thumb.vue'
import ReceiveStockDialog from '../components/product/ReceiveStockDialog.vue' // //// Neoffice — see addStock()
import { useAdminAction } from '../data/api' // //// Neoffice — no `newRequestKey`: the window above holds the request key
import { useCollections } from '../data/collections'
import { errorMessage } from '../data/errors'
import { stockTone } from '../data/format'
import { __ } from '../data/translation'
import { useResourceList } from '../data/useResourceList'
import { ia } from '../ia/store'
import { productRoute } from '../ia/routes'
import { collectionKeys, labelsToKeys } from '../utils/conditionKeys'

const TABS = [
  { label: __('All'), value: 'all' },
  { label: __('Low stock'), value: 'low', counted: true },
  { label: __('Out of stock'), value: 'out', counted: true },
  { label: __('In stock'), value: 'in_stock' },
]

const EMPTY_TABS = {
  low: { title: __('Nothing is running low'), description: __('Sizes at or under their low stock level show up here.') },
  out: { title: __('Nothing is out of stock'), description: __('Sizes with no stock left show up here.') },
  in_stock: { title: __('Nothing is in stock yet'), description: __('Sizes above their low stock level show up here.') },
}

const SORT_CHOICES = [
  { key: 'stock', direction: 'asc', label: __('Stock, low to high') },
  { key: 'stock', direction: 'desc', label: __('Stock, high to low') },
  { key: 'available', direction: 'asc', label: __('Available, low to high') },
  { key: 'product', direction: 'asc', label: __('Product, A to Z') },
  { key: 'sku', direction: 'asc', label: __('SKU, A to Z') },
]

const { collectionOptions, load: loadCollections } = useCollections()
loadCollections()

// Collection, stock and available are server-side figures, not Item fields the Filter could read.
const fields = computed(() => [
  {
    fieldname: 'collection',
    label: __('Collection'),
    fieldtype: 'Select',
    options: collectionOptions.value.map((option) => option.label).join('\n'),
  },
  { fieldname: 'stock', label: __('On hand'), fieldtype: 'Int' },
  { fieldname: 'available', label: __('Available'), fieldtype: 'Int' },
])

const list = useResourceList({
  endpoint: 'inventory.get_inventory',
  rowsKey: 'rows',
  rowKey: 'item_code',
  tabs: TABS,
  emptyTabs: EMPTY_TABS,
  defaultSort: { key: 'stock', direction: 'asc' },
  ascSortKeys: ['stock', 'available', 'committed', 'product', 'sku'],
  filterFields: fields,
  quiet: true,
  params: ({ tab, search, sort, page, pageSize, filters }) => ({
    availability: tab === 'all' ? undefined : tab,
    search: search || undefined,
    sort_by: sort.key,
    sort_order: sort.direction,
    conditions: filters.length
      ? JSON.stringify(labelsToKeys(filters, { collection: collectionKeys(collectionOptions.value) }))
      : undefined,
    start: (page - 1) * pageSize,
    page_length: pageSize,
  }),
})

//// Neoffice — the supplier's columns, when the shop sells from several stocks (the answer says so).
const severalStocks = computed(() => Boolean(list.request.data?.several_stocks))

const columns = computed(() => [
  { key: 'product', label: __('Product'), width: { base: 'minmax(0,1fr)', sm: 'minmax(14rem,1fr)' }, sortKey: 'product' },
  { key: 'sku', label: __('SKU'), width: '10rem', hideBelow: 'lg', sortKey: 'sku' },
  //// Neoffice — the context: alone, the word is another app's.
  { key: 'committed', label: __('Committed', null, 'Stock kept for orders'), width: '6.5rem', hideBelow: 'sm', align: 'end', sortKey: 'committed' },
  { key: 'available', label: __('Available'), width: '6.5rem', hideBelow: 'sm', align: 'end', sortKey: 'available' },
  { key: 'stock', label: __('On hand'), width: { base: 'auto', sm: '7rem' }, align: 'end', sortKey: 'stock' },
  //// Neoffice — at the supplier, on order, sellable online (the French header fits in 9rem); they hide below lg.
  { key: 'at_supplier', label: __('At supplier'), width: '9rem', hideBelow: 'lg', align: 'end', hidden: !severalStocks.value },
  { key: 'on_order', label: __('On order'), width: '6rem', hideBelow: 'lg', align: 'end', hidden: !severalStocks.value },
  { key: 'sellable', label: __('Sellable'), width: '6rem', hideBelow: 'lg', align: 'end', hidden: !severalStocks.value },
])

const availableStock = (item) => item.stock - item.committed
const availableTone = (item) => stockTone(availableStock(item), item.low_stock_level) || 'text-ink-gray-7'
const optionLine = (item) => [item.option, item.size].filter(Boolean).join(' · ')
const sizeName = (item) => [item.product, optionLine(item)].filter(Boolean).join(' · ')
const rowRoute = (item) => (item.product_name ? productRoute(item.product_name) : null)
const selectedLabel = (count) => (count === 1 ? __('1 line selected') : __('{0} lines selected', [count]))

const stockAction = useAdminAction('inventory.set_stock', { quiet: true })

// Resolves to '' once saved, or the refusal (such as stock changed meanwhile) for the popover to show.
async function saveStock(item, quantity) {
  if (quantity === null || quantity < 0) return __('Enter 0 or more.')
  try {
    await stockAction.submit({
      counts: [{ item_code: item.item_code, quantity, expected_quantity: item.stock }],
    })
  } catch (refusal) {
    list.reload()
    return errorMessage(refusal)
  }
  toast.success(__('Stock updated'))
  list.reload()
  return ''
}

//// Neoffice — the product page's window, with its supplier and costs; upstream asked one quantity and no cost in a
//// prompt (see addStock).
const receiveOpen = ref(false)
const receiveRows = ref([])
let receiveView = 0

//// Neoffice — the selected lines become the rows of that window; upstream's prompt added one quantity to each.
function addStock() {
  receiveRows.value = list.rows.value
    .filter((item) => list.selection.value.includes(item.item_code))
    .map((item) => ({ id: item.item_code, title: sizeName(item), onHand: item.stock }))
  if (!receiveRows.value.length) return
  receiveView = list.listView.value
  receiveOpen.value = true
}

//// Neoffice — once the window has added the stock (upstream's prompt did the same in its `onConfirm`).
function stockReceived() {
  if (receiveView === list.listView.value) list.endSelecting()
  list.reload()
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
        @click="list.selecting.value = true"
      />
    </template>
  </AppPageHeader>

  <PageBody>
    <!-- //// Neoffice — :list-class: three more columns with several stocks (21rem), so a wider table; no
         :bulk-busy, the receiving window shows its own progress. -->
    <ResourceList
      :list="list"
      :columns="columns"
      row-key="item_code"
      :row-route="rowRoute"
      :row-height="{ desktop: Math.max(ia.density, 44) }"
      :list-class="severalStocks ? 'sm:min-w-[36rem] lg:min-w-[67rem]' : 'sm:min-w-[36rem] lg:min-w-[46rem]'"
      :search-placeholder="__('Search SKU or product')"
      filter-doctype="Item"
      :sort-choices="SORT_CHOICES"
      selectable
      :bulk-selected-label="selectedLabel"
      :bulk-empty-label="__('Select lines to act on them')"
      :skeleton="{ thumb: 'size-7', lines: 2 }"
      empty-icon="lucide-boxes"
      :empty-title="__('No stock yet')"
      :search-all-label="__('Search all stock')"
    >
      <template #bulk-actions>
        <!-- //// Neoffice — no `:loading`: the receiving window shows its own progress. -->
        <Button :label="__('Add stock')" @click="addStock" />
      </template>

      <template #row="{ item, keyboardRow }">
        <!-- A row link can hold no control, so one stretched link sits under the z-10 stock cell. -->
        <ListRow
          :value="item.item_code"
          :data-keyboard-row="keyboardRow"
          class="relative max-sm:py-2.5"
          :class="{
            'transition-colors duration-150 active:bg-surface-gray-2 sm:rounded-5 sm:hover:bg-surface-gray-1':
              !list.selecting.value && item.product_name,
          }"
        >
          <RouterLink
            v-if="!list.selecting.value && item.product_name"
            :to="productRoute(item.product_name)"
            :aria-label="sizeName(item)"
            class="absolute inset-0 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ink-gray-8 sm:rounded-5"
          />
          <ListCell>
            <div class="flex min-w-0 items-center gap-2.5">
              <Thumb :image="item.image" size="size-7" />
              <div class="min-w-0">
                <p class="truncate text-base-medium text-ink-gray-8" dir="auto" :title="item.product">
                  {{ item.product }}
                </p>
                <!-- Phones hide the Available column, so the count rides on the subline. -->
                <p class="flex min-w-0 items-center text-sm text-ink-gray-6">
                  <span class="truncate" dir="auto">{{ optionLine(item) }}</span>
                  <span class="shrink-0 tabular-nums sm:hidden" :class="availableTone(item)">
                    &nbsp;· {{ __('{0} available', [availableStock(item)]) }}
                  </span>
                </p>
              </div>
            </div>
          </ListCell>
          <ListCell class="max-lg:hidden">
            <span class="truncate text-base text-ink-gray-7">{{ item.item_code }}</span>
          </ListCell>
          <ListCell class="justify-end text-end max-sm:hidden">
            <span class="text-base text-ink-gray-7 tabular-nums">{{ item.committed }}</span>
          </ListCell>
          <ListCell class="justify-end text-end max-sm:hidden">
            <span class="text-base tabular-nums" :class="availableTone(item)">{{ availableStock(item) }}</span>
          </ListCell>
          <ListCell class="relative z-10 justify-end text-end">
            <EditableValue
              align="end"
              :model-value="item.stock"
              :readonly="list.selecting.value"
              :label="__('On hand')"
              :trigger-label="__('Edit stock of {0}', [sizeName(item)])"
              :submit="(quantity) => saveStock(item, quantity)"
            />
          </ListCell>
          <!-- //// Neoffice — the same three columns as the header, shown when the shop sells from several stocks. -->
          <template v-if="severalStocks">
            <ListCell class="justify-end text-end max-lg:hidden">
              <span class="text-base text-ink-gray-8 tabular-nums">{{ item.at_supplier ?? '—' }}</span>
            </ListCell>
            <ListCell class="justify-end text-end max-lg:hidden">
              <span class="text-base text-ink-gray-5 tabular-nums">{{ item.on_order }}</span>
            </ListCell>
            <ListCell class="justify-end text-end max-lg:hidden">
              <span class="text-base text-ink-gray-8 tabular-nums">{{ item.sellable ?? '—' }}</span>
            </ListCell>
          </template>
        </ListRow>
      </template>
    </ResourceList>

    <!-- //// Neoffice — see addStock() -->
    <ReceiveStockDialog v-model:open="receiveOpen" :rows="receiveRows" @received="stockReceived" />
  </PageBody>
</template>
