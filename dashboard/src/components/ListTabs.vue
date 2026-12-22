<!-- //// Neoffice — the views of a list are round chips, the count in its own mark (design board 05, readme §6.13); upstream
     draws a segmented control. Same props and model, so a merge of upstream's file only has to keep this template. -->
<script setup>
import { computed } from 'vue'

//// Neoffice — `total`
const props = defineProps({
  options: { type: Array, required: true },
  // How many rows the chosen view holds; null says nothing.
  total: { type: Number, default: null },
})
const model = defineModel({ type: String, required: true })

//// Neoffice — `labelTabs` writes a counted view « Not published (4) »: the figure moves into the chip's mark.
const chips = computed(() =>
  props.options.map((option) => {
    const [, label = option.label, count = null] = option.label.match(/^(.*) \((\d+)\)$/) ?? []
    return { value: option.value, label, count: option.value === model.value ? (props.total ?? count) : count }
  }),
)
</script>

<template>
  <!-- //// Neoffice — round chips, not a segmented control -->
  <div class="neo-chips max-w-full" role="group" :aria-label="__('Views')">
    <button
      v-for="chip in chips"
      :key="chip.value"
      type="button"
      class="neo-chip"
      :aria-pressed="chip.value === model"
      @click="model = chip.value"
    >
      {{ chip.label }}
      <span v-if="chip.count !== null" class="neo-count">{{ chip.count }}</span>
    </button>
  </div>
</template>
