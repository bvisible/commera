<!-- //// Neoffice — added file (no upstream equivalent): which stocks this product is sold from. Saved at once, apart
     from the product's own draft: the choice lives on its Website Items. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Checkbox, FormControl, toast } from 'frappe-ui'
import { useAdminAction, useAdminRead, trySubmit } from '../../data/api'
import { __ } from '../../data/translation'

const props = defineProps({
  item: { type: String, required: true },
})

const read = useAdminRead('stock_sources.get_product_stock_sources', {
  params: () => ({ item_template: props.item }),
  refetch: true,
  quiet: true,
})
const save = useAdminAction('stock_sources.save_product_stock_sources')

const data = ref(null)
watch(
  () => read.data,
  (value) => value && (data.value = value),
  { immediate: true },
)

const choices = computed(() => [
  { label: __('Automatic: every stock that has it'), value: 'Auto' },
  { label: __('The stocks I choose'), value: 'Custom' },
  { label: __('The store only'), value: 'Off' },
])

async function store(mode, warehouses) {
  const before = data.value
  data.value = { ...before, mode, warehouses }
  if (!(await trySubmit(save, { item_template: props.item, mode, warehouses: JSON.stringify(warehouses) }))) {
    data.value = before
    return
  }
  data.value = save.data
  toast.success(__('Saved'))
}

function toggle(warehouse, checked) {
  const rest = data.value.warehouses.filter((other) => other !== warehouse)
  store('Custom', checked ? [...rest, warehouse] : rest)
}
</script>

<template>
  <section v-if="data?.available" class="rounded-5 border border-outline-gray-1 p-4">
    <h2 class="text-lg font-semibold text-ink-gray-8">{{ __('Stock and sources') }}</h2>
    <FormControl
      class="mt-3"
      type="select"
      :label="__('Sold from')"
      :options="choices"
      :disabled="save.loading"
      :model-value="data.mode"
      @update:model-value="store($event, data.warehouses)"
    />
    <div v-if="data.mode === 'Custom'" class="mt-3 flex flex-col gap-2">
      <Checkbox
        v-for="source in data.sources"
        :key="source.warehouse"
        :label="source.label"
        :disabled="save.loading"
        :model-value="data.warehouses.includes(source.warehouse)"
        @update:model-value="toggle(source.warehouse, $event)"
      />
    </div>
  </section>
</template>
