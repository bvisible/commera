<script setup>
import { computed, ref, watch } from 'vue' //// Neoffice — watch
import { usePageQuery } from '../utils/pageWidth'
import { Badge, Button, Dropdown } from 'frappe-ui' //// Neoffice — Dropdown
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
//// Neoffice — ResponsiveButton left with « Import », now under « + Create ▾ »
import ResourceList from '../components/list/ResourceList.vue'
import Thumb from '../components/Thumb.vue'
import {
  DEFAULT_SORT,
  PRODUCT_TABS,
  filterFields,
  nextSort as productNextSort,
  productException,
  SORT_CHOICES,
  stockSummary,
  tabParams,
  toServerConditions,
} from '../components/product/productList'
import { useAdminRead, useAdminAction } from '../data/api'
import { useResourceList } from '../data/useResourceList'
import { pickCollectionFor, useCollections } from '../data/collections'
//// Neoffice — the crossed-out price of the products list reads to the centime: 19.90 reads CHF19.90, never CHF20.
//// Upstream's `money` rounds to whole units. To remove when upstream's `money` keeps the cents of an amount that has some.
//// The list's own price reads as every document of the ERP writes it (design board 05): CHF 24.00.
import { exactMoney as money, fullPriceRange as priceRange } from '../data/format'
import CreateButton from '../components/neo/CreateButton.vue' //// Neoffice
import ShopFilter from '../components/neo/ShopFilter.vue' //// Neoffice
import ShopsOfProductsDialog from '../components/neo/ShopsOfProductsDialog.vue' //// Neoffice
import { loadShopsOnce, shopsPage } from '../data/shops' //// Neoffice
import { hasShops } from '../ia/shopsTab' //// Neoffice
import { listedVariantCount } from '../data/product'
import { useIsMobile } from '../utils/useIsMobile'
import { productRoute } from '../ia/routes'
import { importsLanded, openImport } from '../data/importFlow'
import { isStorefrontPublished } from '../data/storefront'
import { openAddProduct } from '../data/addProduct'
import {
  confirmRemoveSampleProducts,
  loadSampleProducts,
  loadSampleProductsAction,
  removeSampleProductsAction,
  sampleProductsChanged,
} from '../data/sampleProducts'
import { useBulkAction } from '../utils/useBulkAction'
import { __ } from '../data/translation'

const EMPTY_TABS = {
  published: { title: __('No products published yet'), description: __('Products you publish show up here.') },
  unpublished: { title: __('Every product is published'), description: __('Products not on your store yet show up here.') },
  archived: { title: __('No archived products'), description: __('Products you archive show up here.') },
}

const { collectionOptions, loading: changingCollections, load: loadCollections } = useCollections()
loadCollections()

const fields = computed(() => filterFields(collectionOptions.value.map((option) => option.label)))

const list = useResourceList({
  endpoint: 'catalog.get_products',
  rowsKey: 'products',
  tabs: PRODUCT_TABS,
  emptyTabs: EMPTY_TABS,
  emptyMessages: {
    searchAll: (q) => __('No products match "{0}"', [q]),
    searchInTab: (q, tabLabel) => __('No products match "{0}" in {1}', [q, tabLabel]),
    filters: __('No products match these filters'),
  },
  defaultSort: DEFAULT_SORT,
  nextSort: productNextSort,
  filterFields: fields,
  quiet: true,
  //// Neoffice — one shop's products, also reached from the shop's window (« See its products »).
  extraQuery: { shop: '' },
  narrowingKeys: ['shop'],
  params: ({ tab, search, sort, page, pageSize, filters, shop }) => ({
    ...tabParams(tab),
    shop: shop || undefined, //// Neoffice
    search: search || undefined,
    sort_by: sort.key,
    sort_order: sort.direction,
    conditions: filters.length ? JSON.stringify(toServerConditions(filters, collectionOptions.value)) : undefined,
    start: (page - 1) * pageSize,
    page_length: pageSize,
  }),
})

const { request: productsRequest, tab, selection, listView, endSelecting } = list

//// Neoffice — the shops of each product (design boards 05 and 06): drawn once the server names them and there are several.
const { shop } = list
if (hasShops) loadShopsOnce()
const namesShops = ref(false)
watch(
  () => productsRequest.data,
  (data) => (namesShops.value ||= Boolean(data?.products?.some((product) => product.shops))),
  { immediate: true },
)
const severalShops = computed(() => (shopsPage.value?.shops?.length ?? 0) > 1 && (namesShops.value || Boolean(shop.value)))
const SHOPS_SHOWN = 2
const isChoosingShops = ref(false)
function shopsChanged() {
  endSelecting()
  productsRequest.reload()
}
const moreBulkActions = [
  { label: __('Add to collection'), icon: 'lucide-folder-plus', onClick: () => changeCollection('add') },
  { label: __('Remove from collection'), icon: 'lucide-folder-minus', onClick: () => changeCollection('remove') },
]

watch(importsLanded, () => productsRequest.reload())

const sampleProductsRequest = useAdminRead('sample_products.get_sample_products')
const sampleCount = computed(() => sampleProductsRequest.data?.count ?? 0)

watch(sampleProductsChanged, () => {
  productsRequest.reload()
  sampleProductsRequest.reload()
})

const archiveAction = useAdminAction('catalog.update_product', { quiet: true })
const { running: bulkRunning, run: runBulk } = useBulkAction()

async function archiveSelected() {
  const view = listView.value
  await runBulk('Archive', [...selection.value], (id) => archiveAction.submit({ item_template: id, disabled: 1 }), {
    sentences: {
      all: (count) => (count === 1 ? __('1 product archived') : __('{0} products archived', [count])),
      some: (done, total, failed) => __('{0} of {1} products archived. {2} failed', [done, total, failed]),
    },
    after: ({ failed }) => {
      if (view === listView.value) {
        selection.value = failed.map(({ item }) => item)
        if (!failed.length) endSelecting()
      }
      return productsRequest.reload()
    },
  })
}

function changeCollection(mode) {
  const itemTemplates = [...selection.value]
  pickCollectionFor(itemTemplates, {
    label: itemTemplates.length === 1 ? __('1 product') : __('{0} products', [itemTemplates.length]),
    mode,
    onDone: () => {
      endSelecting()
      productsRequest.reload()
    },
  })
}

const isMobile = useIsMobile()
const isWide = usePageQuery('(min-width: 1024px)')

//// Neoffice — the columns of design board 05: the shops when there are several, then upstream's, the stock as a bare figure.
const columns = computed(() => [
  { key: 'product', label: __('Product'), sortKey: 'title' },
  { key: 'shops', label: __('Shops'), width: { lg: '11rem', xl: '13rem' }, hideBelow: 'lg', hidden: !severalShops.value },
  { key: 'collection', label: __('Collection'), width: '10rem', hideBelow: 'lg' },
  //// Neoffice — narrower than upstream's: a bare figure, and the price to the centime
  { key: 'inventory', label: __('Stock'), width: { sm: '9rem', lg: '11rem' }, hideBelow: 'sm', align: 'end', sortKey: 'stock' },
  { key: 'price', label: __('Public price', null, 'Products'), width: { base: 'auto', sm: '8rem', lg: '9rem' }, align: 'end', sortKey: 'price' },
])

//// Neoffice — the bar's mark already says how many (BulkBar).
const selectedLabel = (count) => (count === 1 ? __('product ticked') : __('products ticked'))
const isSoldOut = (product) => product.stock_status === 'out' && Boolean(product.published_count)

// Show item code only when its letters/digits differ from the title (ignores hyphenated duplicates).
const codeKey = (text) => (text ?? '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')

// The variant count leads: a phone cuts the line short, and the count is what a seller reads.
function productSubtitle(product) {
  const variants = listedVariantCount(product)
  return [
    variants ? (variants === 1 ? __('1 variant') : __('{0} variants', [variants])) : '',
    codeKey(product.name) !== codeKey(product.title) ? product.name : '',
  ].filter(Boolean).join(' · ')
}

function collectionSummary(product) {
  const [first, ...others] = product.collections ?? []
  if (!first) return '—'
  return others.length ? `${first} +${others.length}` : first
}
</script>

<template>
  <!-- //// Neoffice — the products the website sells -->
  <AppPageHeader :title="__('Website products')">
    <template #actions>
      <!-- //// Neoffice — one ink button on the page, « + Create ▾ » (design board 05); upstream has « Import » beside « Add product ». -->
      <CreateButton :makes="__('Add product')" :options="[{ label: __('Import products'), icon: 'lucide-upload', onClick: openImport }]" @create="openAddProduct" />
    </template>
  </AppPageHeader>

  <PageBody>
    <!-- Min widths keep the 1fr product track from collapsing on narrow panes. -->
    <!-- //// Neoffice — `ticks` and `row-height`: boxes on 50px rows, as on design board 05 -->
    <ResourceList
      :list="list"
      :columns="columns"
      ticks
      :row-height="isWide ? 50 : null"
      :row-route="(item) => productRoute(item.name)"
      row-class="max-sm:py-3 sm:max-lg:py-2.5"
      list-class="sm:min-w-120 lg:min-w-160"
      :search-placeholder="__('Search products')"
      filter-doctype="Item"
      :sort-choices="SORT_CHOICES"
      selectable
      :bulk-selected-label="selectedLabel"
      :bulk-empty-label="__('Select products to act on them')"
      :bulk-busy="Boolean(bulkRunning) || changingCollections"
      :skeleton="{ thumb: isMobile ? 'size-8' : '', lines: isMobile ? 3 : 1, rowClass: 'max-sm:py-3 sm:max-lg:py-2.5' }"
      empty-icon="lucide-package"
      :empty-title="__('No products yet')"
      :empty-filtered-icon="list.empty.value.isSearched ? 'lucide-search-x' : 'lucide-inbox'"
      :search-all-label="__('Search all products')"
    >
      <template #banner>
        <div v-if="!isStorefrontPublished && tab === 'published'" class="mb-3 flex items-center gap-2 text-p-sm text-ink-gray-6">
          <span class="lucide-lock size-3.5" aria-hidden="true" />
          {{ __('Your store is private. Preview your products before opening it to shoppers.') }}
        </div>
      </template>

      <!-- //// Neoffice — design board 05: the shops in ink, « Archive » in red, the rest under « All the actions ». -->
      <template v-if="severalShops" #toolbar-filters>
        <ShopFilter v-model="shop" />
      </template>

      <template #bulk-actions>
        <!-- //// Neoffice — upstream's « Add to collection » and « Remove from collection » are under « All the actions » -->
        <Button
          v-if="severalShops"
          :label="__('Put in a shop')"
          icon-left="lucide-store"
          variant="solid"
          theme="gray"
          @click="isChoosingShops = true"
        />
        <!-- //// Neoffice — `ghost`: the bar has one filled button -->
        <Button
          :label="__('Archive')"
          theme="red"
          variant="ghost"
          :loading="bulkRunning === 'Archive'"
          @click="archiveSelected"
        />
        <!-- //// Neoffice -->
        <Dropdown :options="moreBulkActions" align="end">
          <Button :label="__('All the actions')" icon-right="lucide-chevron-down" variant="ghost" :loading="changingCollections" />
        </Dropdown>
      </template>

      <template #before-list>
        <div
          v-if="sampleCount"
          class="mt-3 flex flex-wrap items-center gap-3 rounded-5 border border-outline-gray-1 bg-surface-gray-1 px-3 py-2.5"
        >
          <span class="lucide-flask-conical size-4 shrink-0 text-ink-gray-6" aria-hidden="true" />
          <p class="min-w-0 flex-1 basis-64 text-base text-ink-gray-7">
            {{ __('Demo products are in your catalogue. Remove them when you add your own.') }}
          </p>
          <Button
            variant="outline"
            theme="gray"
            size="md"
            class="shadow-sm !border-transparent"
            :label="__('Remove demo products')"
            :loading="removeSampleProductsAction.loading"
            @click="confirmRemoveSampleProducts"
          />
        </div>
      </template>

      <template #cell-product="{ item }">
        <div class="flex min-w-0 items-center gap-2.5">
          <!-- //// Neoffice — its initial when it has no photo -->
          <Thumb :image="item.image" :name="item.title" />
          <div class="min-w-0">
            <div class="flex min-w-0 items-center gap-2">
              <p
                class="text-base-medium text-ink-gray-8 max-lg:line-clamp-2 max-lg:break-words lg:truncate rtl:text-right"
                dir="auto"
                :title="item.title"
              >
                {{ item.title }}
              </p>
              <!-- //// Neoffice — `!isSoldOut`: the stock column says it. -->
              <Badge
                v-if="productException(item, tab) && !isSoldOut(item)"
                class="shrink-0 max-sm:hidden"
                variant="subtle"
                v-bind="productException(item, tab)"
              />
            </div>
            <p v-if="productSubtitle(item)" class="truncate text-sm text-ink-gray-6 tabular-nums">
              {{ productSubtitle(item) }}
            </p>
            <p class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm sm:hidden">
              <Badge v-if="productException(item, tab)" variant="subtle" v-bind="productException(item, tab)" />
              <span
                v-if="!item.published_count || item.stock_status !== 'out'"
                class="tabular-nums"
                :class="stockSummary(item).tone"
              >
                {{ stockSummary(item).text }}
              </span>
              <span v-if="stockSummary(item).note" class="tabular-nums" :class="stockSummary(item).noteTone">
                {{ stockSummary(item).note }}
              </span>
            </p>
          </div>
        </div>
      </template>

      <!-- //// Neoffice — the shops that sell it, the first ones by their short name. -->
      <template #cell-shops="{ item }">
        <span class="flex min-w-0 items-center gap-1.5" :title="item.shops?.map((entry) => entry.shop).join(', ')">
          <span v-for="entry in item.shops?.slice(0, SHOPS_SHOWN)" :key="entry.shop" class="neo-tag neo-tag--sand min-w-0" :title="entry.shop">
            <span class="truncate">{{ entry.short }}</span>
          </span>
          <span v-if="item.shops?.length > SHOPS_SHOWN" class="neo-line__meta shrink-0">+{{ item.shops.length - SHOPS_SHOWN }}</span>
          <span v-if="!item.shops?.length" class="text-ink-gray-5">—</span>
        </span>
      </template>

      <template #cell-collection="{ item }">
        <span class="truncate text-base text-ink-gray-7" :title="item.collections?.join(', ')">
          {{ collectionSummary(item) }}
        </span>
      </template>

      <template #cell-inventory="{ item }">
        <div class="flex w-full flex-col items-end tabular-nums">
          <!-- //// Neoffice — the column's head says « Stock »: the figure alone, and the words when nothing can sell. -->
          <span v-if="isSoldOut(item)" class="neo-out">{{ __('Sold out') }}</span>
          <span v-else class="text-base text-ink-gray-8">{{ item.stock }}</span>
          <span v-if="stockSummary(item).note" class="text-sm" :class="stockSummary(item).noteTone">
            {{ stockSummary(item).note }}
          </span>
        </div>
      </template>

      <template #cell-price="{ item }">
        <div class="flex w-full flex-col items-end tabular-nums">
          <span class="text-base text-ink-gray-8">{{ priceRange(item.price_from, item.price_to) }}</span>
          <span v-if="item.compare_at" class="text-sm text-ink-gray-6 line-through">
            {{ money(item.compare_at) }}
          </span>
        </div>
      </template>

      <template #empty-actions>
        <Button :label="__('Import')" icon-left="lucide-upload" @click="openImport" />
        <Button
          :label="__('Generate demo products')"
          icon-left="lucide-package-plus"
          :loading="loadSampleProductsAction.loading"
          @click="loadSampleProducts"
        />
        <Button :label="__('Add product')" icon-left="lucide-plus" variant="solid" theme="gray" @click="openAddProduct" />
      </template>
    </ResourceList>
  </PageBody>

  <!-- //// Neoffice — « In which shops? » over the ticked products (design board 06). -->
  <ShopsOfProductsDialog v-model:open="isChoosingShops" :items="[...selection]" @changed="shopsChanged" />
</template>
