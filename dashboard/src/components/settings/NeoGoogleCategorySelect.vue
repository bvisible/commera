<!-- //// Neoffice — added file (no upstream equivalent).
     One of Google's own categories, searched by its words on the server: the list holds more than five thousand. -->
<script setup>
import { computed } from 'vue'
import { Combobox } from 'frappe-ui'
import { useLinkSearch } from '../../data/linkSearch'
import { __ } from '../../data/translation'

const props = defineProps({
  modelValue: { type: String, default: '' },
  currentLabel: { type: String, default: '' },
  // What the feed says without a choice here: the category of a group above.
  inherited: { type: String, default: '' },
  label: { type: String, required: true },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue'])

const search = useLinkSearch('google_feed.search_google_categories', () => ({}), () => props.currentLabel)
const NONE = 'none' // the server reads '' as no category; the picker reads it as nothing chosen
// Not among the results of a search: first in the list, Enter would take it.
const offersNone = computed(() => props.modelValue && (!search.query.value?.trim() || search.query.value === props.currentLabel))
const options = computed(() => {
  const found = new Map((search.results.data ?? []).map((option) => [option.value, option]))
  if (props.modelValue && !found.has(props.modelValue)) {
    found.set(props.modelValue, { value: props.modelValue, label: props.currentLabel || props.modelValue })
  }
  const none = offersNone.value ? [{ value: NONE, label: __('No Google category') }] : []
  return [...none, ...found.values()]
})
</script>

<template>
  <Combobox
    v-model:open="search.open.value"
    v-model:query="search.query.value"
    :model-value="modelValue"
    :options="options"
    :aria-label="label"
    :disabled="disabled"
    :filterable="false"
    :loading="search.results.loading"
    :placeholder="inherited || __('Search a category of Google')"
    @update:model-value="emit('update:modelValue', $event === NONE ? '' : ($event ?? ''))"
  >
    <!-- Whole: two paths often differ by their last word only. -->
    <template #item-label="{ item }">
      <span class="block min-w-0 whitespace-normal break-words leading-snug">{{ item.label }}</span>
    </template>
  </Combobox>
</template>
