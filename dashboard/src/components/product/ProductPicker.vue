<!-- //// Neoffice — added file (no upstream equivalent).
     The window that picks products of the shop by their name or code: several to recommend, one to copy from. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { refDebounced } from '@vueuse/core'
import { TextInput } from 'frappe-ui'
import NeoQuestion from '../neo/NeoQuestion.vue'
import ProductThumb from './ProductThumb.vue'
import { useAdminRead } from '../../data/api'
import { fullMoney } from '../../data/format'
import { __ } from '../../data/translation'

const props = defineProps({
  eyebrow: { type: String, default: '' },
  title: { type: String, required: true },
  action: { type: String, required: true },
  note: { type: String, default: '' },
  leftOut: { type: String, default: '' },
  // The products already there: shown ticked, and not to be ticked again.
  chosen: { type: Array, default: () => [] },
  multiple: { type: Boolean, default: false },
  withSpecifications: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['pick'])
const open = defineModel('open', { type: Boolean, required: true })

const query = ref('')
const search = refDebounced(query, 250)
const picked = ref([])
const results = useAdminRead('product_sheet.search_sheet_products', {
  params: () => ({
    search_text: search.value,
    left_out: props.leftOut || undefined,
    with_specifications: props.withSpecifications ? 1 : 0,
  }),
  refetch: true,
  immediate: false,
})
watch(open, (isOpen) => {
  if (!isOpen) return
  query.value = ''
  picked.value = []
  results.reload()
})

const isPicked = (row) => picked.value.some((each) => each.product === row.product)
// What is ticked stays in sight while another name is typed.
const rows = computed(() => [
  ...picked.value.filter((row) => !(results.data ?? []).some((each) => each.product === row.product)),
  ...(results.data ?? []),
])
function toggle(row) {
  if (!props.multiple) picked.value = [row]
  else picked.value = isPicked(row) ? picked.value.filter((each) => each.product !== row.product) : [...picked.value, row]
}
</script>

<template>
  <NeoQuestion v-model:open="open" :eyebrow="eyebrow" :title="title" :action="action" :loading="loading" :disabled="!picked.length" @submit="emit('pick', picked)">
    <TextInput v-model="query" type="search" autofocus :placeholder="__('Name or code')" :aria-label="__('Search a product')">
      <template #prefix><span class="lucide-search size-4 text-ink-gray-5" aria-hidden="true" /></template>
    </TextInput>
    <div class="neo-question__list mt-3 h-72 overflow-y-auto" :aria-busy="results.loading">
      <label v-for="row in rows" :key="row.product" class="neo-check neo-check--wide">
        <input
          :type="multiple ? 'checkbox' : 'radio'"
          name="product-picker"
          :checked="isPicked(row) || chosen.includes(row.product)"
          :disabled="chosen.includes(row.product)"
          @change="toggle(row)"
        />
        <ProductThumb :src="row.image" />
        <span class="min-w-0 flex-1">
          <span class="neo-line__name block break-words" dir="auto">{{ row.title }}</span>
          <span class="neo-line__meta block">{{ row.is_published ? row.product : `${row.product} · ${__('Not published')}` }}</span>
        </span>
        <span class="neo-line__quiet shrink-0 tabular-nums">{{ row.price == null ? '' : fullMoney(row.price) }}</span>
      </label>
      <p v-if="!rows.length && !results.loading" class="neo-help m-0 py-6 text-center" role="status">
        {{ withSpecifications && !search ? __('No other product has specifications yet.') : __('No product found.') }}
      </p>
    </div>
    <template #foot>
      <p v-if="note" class="neo-help m-0">{{ note }}</p>
    </template>
  </NeoQuestion>
</template>
