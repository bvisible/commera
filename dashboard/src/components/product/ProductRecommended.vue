<!-- //// Neoffice — added file (no upstream equivalent).
     The products shown at the bottom of the page (design board 21): the seller's own first, then those the shop finds. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, Switch } from 'frappe-ui'
import Draggable from 'vuedraggable'
import ProductPicker from './ProductPicker.vue'
import ProductSection from './ProductSection.vue'
import ProductThumb from './ProductThumb.vue'
import RowHandle from './RowHandle.vue'
import { fullMoney } from '../../data/format'
import { rowKey } from '../../data/productSheet'
import { __ } from '../../data/translation'

const props = defineProps({
  draft: { type: Object, required: true },
  item: { type: String, required: true },
})

const rows = computed({
  get: () => props.draft.recommended,
  set: (value) => (props.draft.recommended = value),
})
const completes = computed({
  get: () => !props.draft.only_picked,
  set: (value) => (props.draft.only_picked = !value),
})

const isPicking = ref(false)
function add(products) {
  const chosen = new Set(rows.value.map((row) => row.product))
  rows.value = [...rows.value, ...products.filter((row) => !chosen.has(row.product))]
  isPicking.value = false
}
const remove = (index) => (rows.value = rows.value.filter((_row, at) => at !== index))
const priceOf = (row) => (row.price === '' || row.price == null ? '' : fullMoney(row.price))
</script>

<template>
  <ProductSection id="product-recommended" :title="__('Recommended products')" :hint="__('Your picks come first, at the bottom of the page.')">
    <template #actions>
      <Button icon-left="lucide-plus" :label="__('Add')" :aria-label="__('Add recommended products')" @click="isPicking = true" />
    </template>
    <Draggable v-model="rows" :item-key="rowKey" handle="[data-drag-handle]" :animation="150" tag="ul" class="m-0 list-none p-0">
      <template #item="{ element, index }">
        <li class="neo-row">
          <RowHandle v-model="rows" :index="index" :label="element.title" />
          <ProductThumb :src="element.image" />
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block break-words" dir="auto">{{ element.title }}</span>
            <span v-if="element.is_published === false" class="neo-line__meta block">{{ __('Not published: shoppers do not see it here.') }}</span>
          </span>
          <span class="neo-line__quiet shrink-0 tabular-nums">{{ priceOf(element) }}</span>
          <Button variant="ghost" icon="lucide-x" :label="__('Remove {0}', [element.title])" @click="remove(index)" />
        </li>
      </template>
    </Draggable>
    <div class="neo-row">
      <span class="min-w-0 flex-1">
        <span id="product-completes" class="neo-line__name block">{{ __('Complete by itself') }}</span>
        <span class="neo-help block">{{ completes ? __('The shop adds what is bought with it, then its category.') : __('Only your picks are shown.') }}</span>
      </span>
      <Switch v-model="completes" aria-labelledby="product-completes" />
    </div>
    <ProductPicker
      v-model:open="isPicking"
      :eyebrow="__('Recommended products')"
      :title="__('Which products?')"
      :action="__('Add')"
      :left-out="item"
      :chosen="rows.map((row) => row.product)"
      multiple
      @pick="add"
    />
  </ProductSection>
</template>
