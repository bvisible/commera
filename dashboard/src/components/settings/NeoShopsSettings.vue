<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Shops (design board 01): every shop with its address, who buys, its prices, its products and its state. -->
<script setup>
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Skeleton } from 'frappe-ui'
import NeoBanner from '../neo/NeoBanner.vue'
import NewShopDrawer from '../neo/NewShopDrawer.vue'
import ShopDrawer from '../neo/ShopDrawer.vue'
import { useAdminRead } from '../../data/api'
import { count } from '../../data/format'
import { settingsHeadAction } from '../../data/settingsHead'
import { canVisitShop, loadShops, shopsError, shopsPage, shopState } from '../../data/shops'
import { __ } from '../../data/translation'

const router = useRouter()
const choices = useAdminRead('shops.get_shop_choices', { quiet: true })

const shops = computed(() => shopsPage.value?.shops ?? [])
const figures = computed(() => {
  const totals = shopsPage.value?.totals
  if (!totals) return []
  return [
    { value: count(totals.shops), label: __('Shops') },
    { value: count(totals.products), label: __('Products') },
    ...(totals.to_connect ? [{ value: count(totals.to_connect), label: __('To connect', null, 'Domains figure') }] : []),
  ]
})

const openedName = ref('')
const bornName = ref('')
const isShopOpen = ref(false)
const isNewOpen = ref(false)
function openShop(name) {
  openedName.value = name
  isShopOpen.value = true
}
function created(shop) {
  loadShops()
  bornName.value = shop.name
  openShop(shop.name)
}
const chooseProducts = (shop) => router.push({ path: '/products', query: { shop: shop.name } })

const action = { label: __('Create'), run: () => (isNewOpen.value = true) }
const claim = () => (settingsHeadAction.value = action)
const release = () => settingsHeadAction.value === action && (settingsHeadAction.value = null)
onMounted(() => {
  claim()
  loadShops()
})
onActivated(claim)
onDeactivated(release)
onUnmounted(release)
</script>

<template>
  <div class="flex flex-col gap-4">
    <NeoBanner
      :title="__('Your shops')"
      :sentence="__('Each shop has its address, its products and its prices. One stock, one set of accounts.')"
      :figures="figures"
    />

    <p v-if="shopsError && !shopsPage" class="neo-note">
      {{ __('These could not be loaded.') }}
      <Button :label="__('Try again')" variant="ghost" @click="loadShops()" />
    </p>
    <div v-else-if="!shopsPage" class="neo-lines" aria-hidden="true">
      <Skeleton v-for="row in 3" :key="row" class="h-20 w-full rounded-lg" />
    </div>
    <p v-else-if="!shopsPage.available" class="neo-note">{{ __('Several shops need the Neoffice theme.') }}</p>

    <template v-else>
      <div class="neo-lines" role="list">
        <div class="neo-lines__head neo-grid neo-grid--shops neo-eyebrow" aria-hidden="true">
          <span>{{ __('Shop') }}</span>
          <span>{{ __('Who buys') }}</span>
          <span>{{ __('Prices') }}</span>
          <span>{{ __('Products') }}</span>
          <span>{{ __('State', null, 'A shop') }}</span>
        </div>
        <div v-for="shop in shops" :key="shop.name" class="neo-line neo-line--link neo-grid neo-grid--shops" role="listitem" @click="openShop(shop.name)">
          <div class="flex min-w-0 items-center gap-3">
            <span class="neo-line__mark" aria-hidden="true"><span class="lucide-store size-5" /></span>
            <div class="min-w-0">
              <p class="m-0 flex flex-wrap items-center gap-x-2.5 gap-y-1">
                <button type="button" class="neo-shop__name" @click.stop="openShop(shop.name)">{{ shop.title }}</button>
                <span v-if="shop.is_main" class="neo-count neo-count--signal">{{ __('Main', null, 'The main shop') }}</span>
              </p>
              <a
                v-if="canVisitShop(shop)"
                :href="`https://${shop.domain}`"
                target="_blank"
                rel="noopener"
                class="neo-line__meta inline-flex max-w-full items-center gap-1.5 break-all"
                @click.stop
              >
                {{ shop.domain }} <span class="lucide-external-link size-3 shrink-0" aria-hidden="true" />
              </a>
              <span v-else class="neo-line__meta break-all">{{ shop.domain }}</span>
            </div>
          </div>
          <div class="neo-cell--where min-w-0" :data-label="__('Who buys')">
            <span class="block">{{ shop.audience === 'business' ? __('Businesses') : __('Everyone') }}</span>
            <span v-if="shop.audience === 'business'" class="neo-line__meta block">{{ shop.groups.join(', ') }}</span>
          </div>
          <div class="neo-cell--where min-w-0" :data-label="__('Prices')">
            <span class="block">{{ shop.price_list || __('Public price') }}</span>
            <span v-if="shop.hide_prices" class="neo-line__meta block">{{ __('hidden from visitors') }}</span>
          </div>
          <div class="neo-cell--where min-w-0" :data-label="__('Products')">
            <span class="neo-shop__figure block">{{ count(shop.products) }}</span>
            <span class="neo-line__meta block">{{ shop.catalogue === 'chosen' ? __('chosen products') : __('whole catalogue') }}</span>
          </div>
          <div class="flex min-w-0 items-center justify-between gap-2">
            <span class="neo-pill" :class="`neo-pill--${shopState(shop).tone}`">{{ shopState(shop).label }}</span>
            <span class="lucide-chevron-right size-4 shrink-0 text-ink-gray-6 rtl:rotate-180" aria-hidden="true" />
          </div>
        </div>
      </div>

      <p class="neo-note">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>
          {{ __("A shop decides the address, the products and the price list. The buyer's country always decides the currency and the taxes (Markets).") }}
        </span>
      </p>
    </template>

    <ShopDrawer
      v-if="openedName"
      :key="openedName"
      v-model:open="isShopOpen"
      :shop="openedName"
      :choices="choices.data"
      :is-new="openedName === bornName"
      @saved="loadShops()"
      @go-products="chooseProducts"
    />
    <NewShopDrawer
      v-if="isNewOpen"
      v-model:open="isNewOpen"
      :choices="choices.data"
      :products="shopsPage?.totals?.products ?? 0"
      @created="created"
    />
  </div>
</template>
