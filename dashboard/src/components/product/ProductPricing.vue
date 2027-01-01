<script setup>
import { computed, ref } from 'vue'
import { Button, FormControl } from 'frappe-ui' // //// Neoffice — FormControl (the weight)
import PriceFields from '../PriceFields.vue'
import ProductSection from './ProductSection.vue'
import ReceiveStockDialog from './ReceiveStockDialog.vue'
import EditableStock from './EditableStock.vue'
import { unitsToShip } from './productDetail'
import { b2bEnabled as hasWholesale } from '../../data/boot' // //// Neoffice

// Price and stock for a product sold as one item, edited here instead of through a variant
// dialog naming the placeholder variant. The prices are part of the page's draft and save with
// Save; stock is added straight away, as everywhere else.
const props = defineProps({
  // Bumped by the page each time the draft is reset (Discard) or saved.
  draftVersion: { type: Number, default: 0 },
  product: { type: Object, required: true },
  draft: { type: Object, required: true },
  priceError: { type: String, default: '' },
  originalPriceError: { type: String, default: '' },
})
const emit = defineEmits(['received'])

const receiveOpen = ref(false)
const tracksStock = computed(() => props.product.tracks_stock !== false)
const hasDiscount = ref(false) //// Neoffice — two price fields side by side take the room of two columns

const size = computed(() => props.product.variants[0].sizes[0])
const stockRows = computed(() => [
  { id: size.value.item_code, title: props.product.title, onHand: size.value.stock ?? 0, level: size.value.restock_level },
])

// The page's Add stock (its header, Needs stock) opens this card's dialog.
defineExpose({ openAddStock: () => tracksStock.value && (receiveOpen.value = true) })
</script>

<template>
  <ProductSection id="product-pricing" :title="tracksStock ? __('Price and stock') : __('Price')">
    <!-- Keyed on the draft's version: an Original price revealed with "+ Add original price" but left
         empty is local state, so Discard (which changes no value) would otherwise leave it showing. -->
    <!-- //// Neoffice — price, stock and weight on one line (design board 04); upstream puts the stock under a rule and the weight
         in Shipping. -->
    <div class="grid grid-cols-1 items-start gap-4" :class="hasDiscount ? 'sm:grid-cols-4' : 'sm:grid-cols-3'">
    <PriceFields
      :key="draftVersion"
      :class="{ 'sm:col-span-2': hasDiscount }"
      :price-label="__('Public price')"
      :show-discount-hint="false"
      @discount="hasDiscount = $event"
      v-model:price="draft.price"
      v-model:original-price="draft.originalPrice"
      :price-error="priceError"
      :original-price-error="originalPriceError"
    />

    <!-- //// Neoffice — the stock reads as the fields beside it. It opens its own small window: a count is saved at once. -->
      <div v-if="tracksStock">
        <p class="m-0 mb-1.5 text-sm !leading-[15px] text-ink-gray-6">{{ __('In stock') }}</p>
        <!-- //// Neoffice — upstream's class and `sentence` are left out: the field is drawn as a box -->
        <div class="neo-boxfield">
          <EditableStock
            :size="size"
            :title="product.title"
            align="start"
            @saved="emit('received')"
          />
        </div>
        <p v-if="size.committed" class="mt-1 text-sm text-ink-gray-6 tabular-nums">
          {{ unitsToShip(size.committed) }}
        </p>
      </div>
      <!-- //// Neoffice — upstream has it in Shipping -->
      <FormControl v-model.number="draft.weight" type="number" inputmode="decimal" :label="__('Weight (kg)')" placeholder="0" />
    </div>
    <div class="mt-3 flex flex-wrap items-center justify-between gap-3">
      <p class="neo-help m-0">{{ hasWholesale ? __('Wholesale prices come from the price lists.') : '' }}</p>
      <!-- //// Neoffice — the field above is a box of its own, so the button says for itself when there is stock to add -->
      <Button v-if="tracksStock" :label="__('Add stock')" icon-left="lucide-package-plus" @click="receiveOpen = true" />
    </div>
    <!-- //// -->

    <!-- //// Neoffice — how it sells (ProductSelling) -->
    <slot />

    <ReceiveStockDialog v-if="tracksStock" v-model:open="receiveOpen" :rows="stockRows" @received="emit('received')" />
  </ProductSection>
</template>
