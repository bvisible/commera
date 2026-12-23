<!-- //// Neoffice — added file (no upstream equivalent).
     « Shops » (design board 04): which shops sell this product, and at what price there. A tick is part of the page's draft: the
     page's Save writes it, its Discard puts it back. Not drawn with a single shop: there is nothing to choose. -->
<script setup>
import { computed, onMounted, ref } from 'vue'
import { callListings } from '../../data/shopListings'
import { loadShopsOnce, shopsPage } from '../../data/shops'
import { errorMessage } from '../../data/errors'
import { fullMoney } from '../../data/format'
import { __ } from '../../data/translation'

const props = defineProps({
  item: { type: String, required: true },
  saving: { type: Boolean, default: false },
  published: { type: Boolean, default: true },
  // « 25 – 150 » for a gift card: the buyer chooses, and each shop sells it alike.
  range: { type: String, default: '' },
})

const listing = ref(null)
const ticked = ref([])
const refusal = ref('')

const listedIn = (data) => data.shops.filter((shop) => shop.listed).map((shop) => shop.shop)
function show(data) {
  listing.value = data
  ticked.value = listedIn(data)
  refusal.value = ''
}

onMounted(async () => {
  await loadShopsOnce()
  if ((shopsPage.value?.shops?.length ?? 0) < 2) return
  const { data } = await callListings('get_product_shops', { item_code: props.item })
  if (data) show(data)
})

const isShown = computed(() => (listing.value?.of ?? 0) > 1)
const isDirty = computed(() => Boolean(listing.value) && listing.value.shops.some((shop) => shop.listed !== ticked.value.includes(shop.shop)))

const rows = computed(() =>
  listing.value.shops.map((shop) => {
    const isTicked = ticked.value.includes(shop.shop)
    return { ...shop, isTicked, ...priceOf(shop, isTicked) }
  }),
)
function priceOf(shop, isTicked) {
  if (isTicked && !shop.listed) return { price: '—', note: __('sold here once saved') }
  if (!isTicked) return { price: '—', note: shop.listed ? __('taken off once saved') : __('not sold here') }
  if (listing.value.price_on_request) return { price: __('On request', null, 'The price of a product'), note: shop.price_label ?? '' }
  if (props.range) return { price: props.range, note: __('as chosen', null, 'The price of a gift card') }
  return { price: shop.price == null ? __('No price') : fullMoney(shop.price, shop.currency), note: shop.price_label ?? '' }
}

function toggle(name) {
  refusal.value = ''
  ticked.value = ticked.value.includes(name) ? ticked.value.filter((shop) => shop !== name) : [...ticked.value, name]
}

// A refusal (the product must stay in one shop) is said under the ticks it is about, which stay as the merchant left them.
async function save() {
  refusal.value = ''
  const { data, error } = await callListings('set_product_shops', { item_code: props.item, shops: ticked.value })
  if (error) {
    refusal.value = errorMessage(error)
    return false
  }
  show(data)
  return true
}

defineExpose({ isDirty, save, discard: () => listing.value && show(listing.value) })
</script>

<template>
  <section v-if="isShown" class="neo-card neo-card--accent" :aria-label="__('Shops')">
    <div class="mb-2 flex flex-wrap items-baseline justify-between gap-x-3">
      <h2 class="neo-card__title !m-0">{{ __('Shops') }}</h2>
      <span class="neo-help">{{ published ? __('sold in {0} of {1}', [ticked.length, listing.of]) : __('in {0} of {1} once published', [ticked.length, listing.of]) }}</span>
    </div>
    <label v-for="row in rows" :key="row.shop" class="neo-row neo-check !min-h-0 !border-b-0">
      <input type="checkbox" :checked="row.isTicked" :disabled="saving" @change="toggle(row.shop)" />
      <span class="min-w-0 flex-1">
        <span class="neo-line__name block break-words" :class="{ 'text-ink-gray-6': !row.isTicked }">{{ row.title }}</span>
        <!-- An address too long for its place is cut at a dot. -->
        <span v-if="row.domain" class="neo-help block break-words">
          <template v-for="(part, index) in row.domain.split('.')" :key="index"><template v-if="index">.<wbr /></template>{{ part }}</template>
        </span>
      </span>
      <span class="max-w-[45%] shrink-0 text-end">
        <span class="neo-line__name block tabular-nums" :class="{ 'text-ink-gray-6': !row.isTicked }">{{ row.price }}</span>
        <span class="neo-help block">{{ row.note }}</span>
      </span>
    </label>
    <p v-if="refusal" class="neo-error" role="alert">{{ refusal }}</p>
    <p class="neo-note mb-0 mt-2">
      <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>{{ __('A new product is on sale in the shops that sell the whole catalogue.') }}</span>
    </p>
  </section>
</template>
