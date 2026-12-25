<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Shops (design board 01): every shop and its state. One opens in the same place, one level down (ShopSheet.vue). -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button, Skeleton } from 'frappe-ui'
import NeoSettingsPane from '../neo/NeoSettingsPane.vue'
import NewShopDrawer from '../neo/NewShopDrawer.vue'
import ShopSheet from '../neo/ShopSheet.vue'
import { useAdminRead } from '../../data/api'
import { count } from '../../data/format'
import { canVisitShop, loadShops, shopsError, shopsPage, shopState } from '../../data/shops'
import { __ } from '../../data/translation'
import { onSettingsClose } from '../../ia/settings'

const props = defineProps({ active: { type: Boolean, default: false } })

const route = useRoute()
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

// Who buys and at which prices, then what the shop sells: the two lines under its address.
function buyers(shop) {
  const whom = shop.audience === 'business' ? [__('Businesses'), shop.groups.join(', ')] : [__('Everyone')]
  return [...whom, shop.price_list || __('Public price'), shop.hide_prices && __('hidden from visitors')].filter(Boolean).join(' · ')
}
function catalogue(shop) {
  const products = shop.products === 1 ? __('1 product') : __('{0} products', [count(shop.products)])
  return [products, shop.catalogue === 'chosen' ? __('chosen products') : __('whole catalogue')].join(' · ')
}

const openedName = ref('')
const isNewOpen = ref(false)
const list = ref(null)
async function closeShop(name) {
  const position = shops.value.findIndex((shop) => shop.name === name)
  openedName.value = ''
  await nextTick()
  list.value?.querySelectorAll('.neo-shop__name')[position]?.focus()
}
function created(shop) {
  loadShops()
  openedName.value = shop.name
}
onSettingsClose(() => (openedName.value = ''))
const chooseProducts = (shop) => router.push({ path: '/products', query: { shop: shop.name } })

watch(() => props.active, (isActive) => isActive && loadShops(), { immediate: true })
// « Manage the shop », beside each website on the desk, names its shop (neoffice_theme's shop_state.js).
watch(() => (props.active && route.query.shop) || '', (name) => name && (openedName.value = String(name)), { immediate: true })
</script>

<template>
  <ShopSheet
    v-if="openedName"
    :key="openedName"
    :shop="openedName"
    :choices="choices.data"
    :active="active"
    @back="closeShop"
    @saved="loadShops()"
    @go-products="chooseProducts"
  />
  <NeoSettingsPane
    v-else
    :title="__('Shops')"
    :sentence="__('Each shop has its address, its products and its prices. One stock, one set of accounts.')"
    :figures="figures"
  >
    <template #actions>
      <Button variant="solid" theme="gray" icon-left="lucide-plus" :label="__('Create')" @click="isNewOpen = true" />
    </template>

    <p v-if="shopsError && !shopsPage" class="neo-note">
      {{ __('These could not be loaded.') }}
      <Button :label="__('Try again')" variant="ghost" @click="loadShops()" />
    </p>
    <div v-else-if="!shopsPage" class="neo-lines" aria-hidden="true">
      <Skeleton v-for="row in 3" :key="row" class="h-20 w-full rounded-lg" />
    </div>
    <p v-else-if="!shopsPage.available" class="neo-note">{{ __('Several shops need the Neoffice theme.') }}</p>

    <template v-else>
      <div ref="list" class="neo-set" role="list">
        <div v-for="shop in shops" :key="shop.name" class="neo-set__row neo-set__row--link" role="listitem" @click="openedName = shop.name">
          <span class="neo-line__mark" aria-hidden="true"><span class="lucide-store size-5" /></span>
          <div class="neo-set__text">
            <p class="m-0 flex flex-wrap items-center gap-x-2.5 gap-y-1">
              <button type="button" class="neo-shop__name" @click.stop="openedName = shop.name">{{ shop.title }}</button>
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
            <p class="neo-set__where">{{ buyers(shop) }}</p>
            <p class="neo-set__where">{{ catalogue(shop) }}</p>
          </div>
          <div class="neo-set__acts">
            <span class="neo-pill" :class="`neo-pill--${shopState(shop).tone}`">{{ shopState(shop).label }}</span>
            <span class="lucide-chevron-right size-4 shrink-0 text-ink-gray-6 rtl:rotate-180" aria-hidden="true" />
          </div>
        </div>
      </div>

      <p class="neo-note">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>
          {{ __('A shop decides') }} <strong>{{ __('the address, the products and the price list') }}</strong
          >. {{ __("The buyer's country always decides the currency and the taxes (Markets).") }}
        </span>
      </p>
    </template>
  </NeoSettingsPane>

  <NewShopDrawer
    v-if="isNewOpen"
    v-model:open="isNewOpen"
    :choices="choices.data"
    :products="shopsPage?.totals?.products ?? 0"
    @created="created"
  />
</template>
