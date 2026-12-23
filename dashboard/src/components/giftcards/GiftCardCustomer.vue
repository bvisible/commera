<!-- //// Neoffice — added file (no upstream equivalent).
     Whose a gift card is: any customer of the ERP, searched on the server; the till sells cards too. -->
<script setup>
import { computed } from 'vue'
import { Combobox } from 'frappe-ui'
import { useLinkSearch } from '../../data/linkSearch'
import { __ } from '../../data/translation'

const props = defineProps({
  // The name of the customer already chosen: the search alone does not return it.
  name: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})
// `picked` carries the row the server gave, with its email.
const emit = defineEmits(['picked'])
const customer = defineModel({ type: String, default: '' })

const search = useLinkSearch(
  'gift_cards.find_card_customers',
  () => ({}),
  () => props.name || customer.value,
)
const options = computed(() => {
  const found = new Map((search.results.data ?? []).map((row) => [row.value, row]))
  if (customer.value && !found.has(customer.value)) found.set(customer.value, { value: customer.value, label: props.name || customer.value })
  return [...found.values()]
})

function pick(value) {
  customer.value = value ?? ''
  emit('picked', options.value.find((row) => row.value === value) ?? null)
}
</script>

<template>
  <Combobox
    v-model:open="search.open.value"
    v-model:query="search.query.value"
    class="w-full"
    :model-value="customer"
    :options="options"
    :disabled="disabled"
    :filterable="false"
    :loading="search.results.loading"
    :placeholder="__('Name or email')"
    :empty-text="__('No results')"
    @update:model-value="pick"
  />
</template>
