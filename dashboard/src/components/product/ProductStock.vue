<!-- //// Neoffice — added file (no upstream equivalent).
     The « Stock » tab of a product (design board 04): what is in stock for each thing sold, corrected where it is read. A count is
     saved at once, as everywhere else in the shop: only the form's fields wait for Save. -->
<script setup>
import { computed } from 'vue'
import { Button } from 'frappe-ui'
import EditableStock from './EditableStock.vue'
import ProductSection from './ProductSection.vue'
import { stockRows, unitsToShip } from './productDetail'
import { __ } from '../../data/translation'

const props = defineProps({ product: { type: Object, required: true } })
const emit = defineEmits(['open', 'saved'])

const rows = computed(() => stockRows(props.product))
</script>

<template>
  <ProductSection :title="__('In stock')" :hint="__('A corrected count is saved at once.')">
    <template #actions>
      <Button :label="__('Add stock')" icon-left="lucide-package-plus" @click="emit('open', null)" />
    </template>
    <ul class="m-0 list-none p-0">
      <li v-for="row in rows" :key="row.id" class="neo-row">
        <span class="min-w-0 flex-1">
          <span class="neo-line__name block break-words">{{ row.title }}</span>
          <span v-if="row.size.committed" class="neo-help block tabular-nums">{{ unitsToShip(row.size.committed) }}</span>
        </span>
        <EditableStock :size="row.size" :title="row.title" :level="product.restock_level" sentence @saved="emit('saved')" />
      </li>
    </ul>
  </ProductSection>
</template>
