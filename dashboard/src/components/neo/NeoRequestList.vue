<!-- //// Neoffice — added file (no upstream equivalent).
     Customers › Business account requests (board c-liste): what visitors, people with an opening link and customers of the shop
     ask, in one list. It takes the Customers page's own list (its tabs, search, sort and paging) and draws other rows. -->
<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ResourceList from '../list/ResourceList.vue'
import AccountRequestDrawer from './AccountRequestDrawer.vue'
import RefusedRequestsDrawer from './RefusedRequestsDrawer.vue'
import { originOf, receivedText } from './accountRequest'
import { count, longDate } from '../../data/format'
import { __ } from '../../data/translation'

const props = defineProps({ list: { type: Object, required: true } })

const request = props.list.request
const rows = computed(() => request.data?.requests ?? [])
const settled = computed(() => !request.loading && !request.error)
const found = props.list.empty
const list = {
  ...props.list,
  rows,
  // The rows of the tab just left are not these.
  isInitialLoading: computed(() => Boolean(request.loading && !rows.value.length)),
  isRefreshing: computed(() => Boolean(request.loading && rows.value.length)),
  isEmpty: computed(() => settled.value && !rows.value.length),
  empty: computed(() => (found.value.isSearched ? { ...found.value, title: __('No request matches that search') } : found.value)),
}

const SORTS = [
  { key: 'since', direction: 'desc', label: __('Latest requests') },
  { key: 'name', direction: 'asc', label: __('Company name') },
]
const columns = [
  { key: 'asker', label: __('Who asks'), width: { base: 'minmax(0,1fr)', md: 'minmax(16rem,2.2fr)' }, sortKey: 'name' },
  { key: 'city', label: __('City'), width: { lg: 'minmax(7rem,.8fr)' }, hideBelow: 'lg' },
  { key: 'shop', label: __('Shop'), width: { md: 'minmax(9rem,1fr)' }, hideBelow: 'md' },
  { key: 'origin', label: __('Comes from'), width: { md: 'minmax(8rem,.9fr)' }, hideBelow: 'md' },
  { key: 'received', label: __('Received', null, 'A business account request'), width: { base: 'auto', md: 'minmax(8rem,.8fr)' }, sortKey: 'since' },
]

// The window has an address: the bell and the e-mail of a request open it, and « Back » closes it.
const route = useRoute()
const router = useRouter()
const requestRoute = (key) => ({ path: route.path, query: { ...route.query, request: key || undefined } })
const opened = computed({
  get: () => String(route.query.request ?? ''),
  set: (key) => (key ? router.push(requestRoute(key)) : router.replace(requestRoute(''))),
})

const refused = computed(() => request.data?.refused)
const refusedText = computed(() =>
  refused.value.count === 1
    ? __('1 refused request, on {0}.', [longDate(refused.value.latest)])
    : __('{0} refused requests, the last one on {1}.', [count(refused.value.count), longDate(refused.value.latest)]),
)
const isRefusedOpen = ref(false)
function pick(key) {
  isRefusedOpen.value = false
  opened.value = key
}
</script>

<template>
  <ResourceList
    :list="list"
    :columns="columns"
    row-key="key"
    :row-route="(item) => requestRoute(item.key)"
    :row-height="{ desktop: 60 }"
    row-class="max-md:py-2.5"
    :search-placeholder="__('Search a request')"
    :sort-choices="SORTS"
    empty-icon="lucide-inbox"
  >
    <template #cell-asker="{ item }">
      <div class="min-w-0">
        <div class="flex min-w-0 items-center gap-2">
          <p class="truncate text-base-medium text-ink-gray-8" dir="auto" :title="item.title">{{ item.title }}</p>
          <span v-if="item.look_alike" class="neo-pill neo-pill--warn shrink-0 !px-2.5 !py-0.5 !text-xs max-md:!hidden">{{ __('Looks like a customer') }}</span>
        </div>
        <p class="truncate text-sm text-ink-gray-6 max-md:hidden" dir="auto">{{ [item.contact, item.email].filter(Boolean).join(' · ') }}</p>
        <p class="truncate text-sm text-ink-gray-6 md:hidden">{{ [originOf(item.origin), item.shop].filter(Boolean).join(' · ') }}</p>
        <p v-if="item.look_alike" class="m-0 mt-1.5 md:hidden"><span class="neo-pill neo-pill--warn !px-2.5 !py-0.5 !text-xs">{{ __('Looks like a customer') }}</span></p>
      </div>
    </template>
    <template #cell-city="{ item }"><span class="truncate text-base text-ink-gray-7" dir="auto">{{ item.city ?? '—' }}</span></template>
    <template #cell-shop="{ item }"><span class="truncate text-base text-ink-gray-7" dir="auto">{{ item.shop ?? '—' }}</span></template>
    <template #cell-origin="{ item }"><span class="truncate text-base text-ink-gray-7">{{ originOf(item.origin) }}</span></template>
    <template #cell-received="{ item }"><span class="truncate text-base text-ink-gray-7 tabular-nums">{{ receivedText(item.received) }}</span></template>
  </ResourceList>

  <p v-if="refused?.count" class="m-0 mt-5 flex flex-wrap items-center gap-x-3 gap-y-1 px-3">
    <span class="neo-help">{{ refusedText }}</span>
    <button type="button" class="neo-textlink" @click="isRefusedOpen = true">{{ __('See them', null, 'The refused requests') }} →</button>
  </p>

  <RefusedRequestsDrawer v-model:open="isRefusedOpen" @pick="pick" />
  <AccountRequestDrawer v-model:request="opened" @answered="request.reload()" />
</template>
