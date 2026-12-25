<!-- //// Neoffice — added file (no upstream equivalent).
     Orders › Carts: what shoppers put in their cart and did not order (api/admin/neo_carts.py). It takes the orders' own list
     (its tabs, search and paging) and draws other rows. -->
<script setup>
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ResourceList from '../list/ResourceList.vue'
import CartDrawer from './CartDrawer.vue'
import { contentsOf, reminderText } from './cartText'
import { moneyIn, shortDate } from '../../data/format'
import { loadShopsOnce, severalShops } from '../../data/shops'
import { __ } from '../../data/translation'

const props = defineProps({ list: { type: Object, required: true } })
onMounted(loadShopsOnce)

const request = props.list.request
const rows = computed(() => request.data?.carts ?? [])
const list = {
  ...props.list,
  rows,
  // The rows of the tab just left are not these.
  isInitialLoading: computed(() => Boolean(request.loading && !rows.value.length)),
  isRefreshing: computed(() => Boolean(request.loading && rows.value.length)),
  isEmpty: computed(() => !request.loading && !request.error && !rows.value.length),
  empty: computed(() => {
    const said = props.list.empty.value
    return said.isSearchOnly ? { ...said, title: __('No cart matches "{0}"', [props.list.search.value]) } : said
  }),
}

const columns = computed(() => [
  { key: 'shopper', label: __('Shopper'), width: { base: 'minmax(0,1fr)', md: 'minmax(12rem,1.2fr)' } },
  { key: 'contents', label: __('In the cart'), width: { md: 'minmax(10rem,1.6fr)' }, hideBelow: 'md' },
  { key: 'shop', label: __('Shop'), width: { xl: 'minmax(8rem,.8fr)' }, hideBelow: 'xl', hidden: !severalShops.value },
  { key: 'touched', label: __('Last activity'), width: { lg: '7.5rem' }, hideBelow: 'lg' },
  { key: 'reminder', label: __('Reminder', null, 'The reminder of a cart'), width: { lg: 'minmax(7rem,.7fr)' }, hideBelow: 'lg' },
  { key: 'amount', label: __('Amount'), width: { base: 'auto', md: '7rem' }, align: 'end' },
])

// The window has an address: « Back » closes it.
const route = useRoute()
const router = useRouter()
const cartRoute = (key) => ({ path: route.path, query: { ...route.query, cart: key || undefined } })
const opened = computed({
  get: () => String(route.query.cart ?? ''),
  set: (key) => (key ? router.push(cartRoute(key)) : router.replace(cartRoute(''))),
})
</script>

<template>
  <ResourceList
    :list="list"
    :columns="columns"
    row-key="key"
    :row-route="(item) => cartRoute(item.key)"
    :row-height="{ desktop: 60 }"
    row-class="max-md:py-2.5"
    :search-placeholder="__('Search a shopper')"
    empty-icon="lucide-shopping-cart"
  >
    <template #cell-shopper="{ item }">
      <div class="min-w-0">
        <p class="truncate text-base-medium text-ink-gray-8" dir="auto">{{ item.buyer || item.email || __('Visitor') }}</p>
        <p v-if="item.buyer && item.email" class="truncate text-sm text-ink-gray-6 max-md:hidden" dir="auto">{{ item.email }}</p>
        <p class="truncate text-sm text-ink-gray-6 md:hidden">{{ contentsOf(item) }}</p>
      </div>
    </template>
    <template #cell-contents="{ item }"><span class="truncate text-base text-ink-gray-7" :title="contentsOf(item)">{{ contentsOf(item) }}</span></template>
    <template #cell-shop="{ item }"><span class="truncate text-base text-ink-gray-7" dir="auto">{{ item.shop ?? '—' }}</span></template>
    <template #cell-touched="{ item }"><span class="text-base text-ink-gray-7 tabular-nums">{{ shortDate(item.last_activity_on) }}</span></template>
    <template #cell-reminder="{ item }"><span class="truncate text-base text-ink-gray-7">{{ reminderText(item.reminder) || '—' }}</span></template>
    <template #cell-amount="{ item }">
      <span class="text-end">
        <span class="block text-base text-ink-gray-8 tabular-nums">{{ moneyIn(item.amount) }}</span>
        <span class="block text-sm text-ink-gray-6 lg:hidden">{{ shortDate(item.last_activity_on) }}</span>
      </span>
    </template>
  </ResourceList>

  <CartDrawer v-model:cart="opened" @reminded="request.reload()" />
</template>
