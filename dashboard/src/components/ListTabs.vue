<!-- //// Neoffice — the views of a list are round chips, the count in its own mark (design board 05, readme §6.13); upstream
     draws a segmented control. Same props and model, so a merge of upstream's file only has to keep this template. -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue' //// Neoffice — the strip follows the chosen view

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

//// Neoffice — on a phone the strip runs off the screen: a view opened by its address must not stay out of sight.
const strip = ref(null)
watch(
  [model, chips],
  async () => {
    await nextTick()
    const chosen = strip.value?.querySelector('[aria-pressed="true"]')
    if (!chosen) return
    const box = strip.value.getBoundingClientRect()
    const chip = chosen.getBoundingClientRect()
    if (chip.left < box.left || chip.right > box.right) strip.value.scrollLeft += chip.left + chip.width / 2 - box.left - box.width / 2
  },
  { immediate: true },
)
</script>

<template>
  <!-- //// Neoffice — round chips, not a segmented control -->
  <div ref="strip" class="neo-chips max-w-full" role="group" :aria-label="__('Views')">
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
