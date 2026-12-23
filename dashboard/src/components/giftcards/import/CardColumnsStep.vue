<!-- //// Neoffice — added file (no upstream equivalent). The import of gift cards, step 2: which column holds what. -->
<script setup>
import { computed } from 'vue'
import { Select, Spinner } from 'frappe-ui'
import ToneBadge from '../../import/ToneBadge.vue'
import { FIELDS, NO_COLUMN } from '../../../data/giftCardImport'
import { __ } from '../../../data/translation'

const props = defineProps({ importer: { type: Object, required: true } })
const { flow, isMissing, setColumn } = props.importer

const options = computed(() => [
  { value: NO_COLUMN, label: __('Not in my file') },
  ...flow.found.headers.map((header, index) => ({ value: String(index), label: header || __('Column {0}', [index + 1]) })),
])
const valueOf = (field) => {
  if (isMissing(field)) return undefined
  return flow.columns[field.key] === undefined ? NO_COLUMN : String(flow.columns[field.key])
}
// The first lines of the chosen column, to recognise it.
const sampleOf = (field) => {
  const place = flow.columns[field.key]
  return place === undefined ? '' : flow.found.samples.map((line) => line[place]).filter(Boolean).join(', ')
}
</script>

<template>
  <div class="space-y-6">
    <div>
      <h2 class="text-lg-semibold text-ink-gray-9">{{ __('Match your columns') }}</h2>
      <p class="mt-1.5 text-p-base text-ink-gray-6">{{ __('The titles of your file told us most of it. Check what is left on each card: a file often holds the first amount too.') }}</p>
    </div>

    <div class="overflow-hidden rounded-5 border border-outline-gray-1">
      <div class="hidden grid-cols-2 gap-4 border-b border-outline-gray-1 bg-surface-gray-1 px-5 py-2.5 sm:grid">
        <span class="text-sm text-ink-gray-6">{{ __('What we need') }}</span>
        <span class="text-sm text-ink-gray-6">{{ __('Column in your file') }}</span>
      </div>
      <div class="divide-y divide-outline-gray-1">
        <div v-for="field in FIELDS" :key="field.key" class="flex flex-col gap-2 px-4 py-3 sm:grid sm:grid-cols-2 sm:items-center sm:gap-4 sm:px-5">
          <div class="min-w-0">
            <div class="text-base text-ink-gray-8">{{ field.label }}<template v-if="field.needed"> *</template></div>
            <div v-if="sampleOf(field)" class="truncate text-sm text-ink-gray-6">{{ sampleOf(field) }}</div>
          </div>
          <div class="flex min-w-0 items-center gap-2">
            <Select class="min-w-0 flex-1" :model-value="valueOf(field)" :options="options" :placeholder="__('Choose')" :aria-label="field.label" @update:model-value="(place) => setColumn(field.key, place)" />
            <ToneBadge v-if="isMissing(field)" class="shrink-0" :label="__('Check this')" />
          </div>
        </div>
      </div>
    </div>

    <p v-if="flow.isReading" class="flex items-center gap-2 text-sm text-ink-gray-6"><Spinner class="size-3.5" />{{ __('Checking your columns…') }}</p>
  </div>
</template>
