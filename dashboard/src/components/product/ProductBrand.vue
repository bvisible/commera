<!-- //// Neoffice — added file (no upstream equivalent): the brand of the product, one of the company's (design board 21). -->
<script setup>
import { computed, ref } from 'vue'
import { refDebounced } from '@vueuse/core'
import { Combobox } from 'frappe-ui'
import ProductSection from './ProductSection.vue'
import { useAdminRead } from '../../data/api'
import { __ } from '../../data/translation'

const props = defineProps({ draft: { type: Object, required: true } })

const query = ref('')
const search = refDebounced(query, 250)
const results = useAdminRead('product_sheet.get_brand_choices', { params: () => ({ search_text: search.value }), refetch: true })

const brand = computed({
  get: () => props.draft.brand || null,
  set: (value) => (props.draft.brand = value ?? ''),
})
const options = computed(() => {
  const found = results.data ?? []
  const own = brand.value && !found.some((option) => option.value === brand.value) ? [{ label: brand.value, value: brand.value }] : []
  return [...own, ...found]
})
</script>

<template>
  <ProductSection :title="__('Brand', null, 'The brand of a product')">
    <template v-if="brand" #actions>
      <button type="button" class="neo-textlink" @click="brand = null">{{ __('Remove') }}</button>
    </template>
    <Combobox
      v-model="brand"
      v-model:query="query"
      class="w-full"
      :options="options"
      :filterable="false"
      :loading="results.loading"
      :placeholder="__('No brand')"
      :aria-label="__('Brand', null, 'The brand of a product')"
    />
  </ProductSection>
</template>
