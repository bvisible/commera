<!-- //// Neoffice — added file (no upstream equivalent).
     « Offered where, and to whom » (design board 07d): the shops and the customer groups of a payment or delivery method,
     ticked. Nothing ticked means every one (the note under the columns says when that is not true). -->
<script setup>
import { count } from '../../data/format'
import { __ } from '../../data/translation'

const props = defineProps({
  options: { type: Object, required: true },
  shops: { type: Array, required: true },
  groups: { type: Array, required: true },
  disabled: { type: Boolean, default: false },
})

const emit = defineEmits(['change'])

function customersText(group) {
  const customers = props.options.customers[group] ?? 0
  return customers === 1 ? __('1 customer') : __('{0} customers', [count(customers)])
}

function toggle(list, value, checked) {
  return checked ? [...list, value] : list.filter((item) => item !== value)
}
</script>

<template>
  <div class="neo-field-grid">
    <fieldset v-if="props.options.shops?.length" class="m-0 min-w-0 border-0 p-0">
      <legend class="neo-eyebrow mb-1 w-full border-b border-outline-gray-2 pb-1">{{ __('In which shops') }}</legend>
      <label v-for="shop in props.options.shops" :key="shop" class="neo-check">
        <input
          type="checkbox"
          :checked="props.shops.includes(shop)"
          :disabled="props.disabled"
          @change="emit('change', { shops: toggle(props.shops, shop, $event.target.checked) })"
        />
        <span class="min-w-0 flex-1 truncate" :title="shop">{{ shop }}</span>
      </label>
    </fieldset>
    <fieldset v-if="props.options.customer_groups?.length" class="m-0 min-w-0 border-0 p-0">
      <legend class="neo-eyebrow mb-1 w-full border-b border-outline-gray-2 pb-1">{{ __('For which customer groups') }}</legend>
      <label v-for="group in props.options.customer_groups" :key="group" class="neo-check">
        <input
          type="checkbox"
          :checked="props.groups.includes(group)"
          :disabled="props.disabled"
          @change="emit('change', { customer_groups: toggle(props.groups, group, $event.target.checked) })"
        />
        <span class="min-w-0 flex-1 truncate" :title="group">{{ group }}</span>
        <span v-if="props.options.customers" class="neo-line__meta shrink-0">{{ customersText(group) }}</span>
      </label>
    </fieldset>
  </div>
</template>
