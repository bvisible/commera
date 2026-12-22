<!-- //// Neoffice — added file (no upstream equivalent).
     A field that holds several names, each in a pill with its cross, and « + » to add one (design board 02). -->
<script setup>
import { computed } from 'vue'
import { Dropdown } from 'frappe-ui'
import { __ } from '../../data/translation'

const props = defineProps({
  options: { type: Array, required: true },
  addLabel: { type: String, required: true },
  disabled: { type: Boolean, default: false },
})
const picked = defineModel({ type: Array, required: true })

const labels = computed(() => new Map(props.options.map((option) => [option.value, option.label])))
const rest = computed(() =>
  props.options
    .filter((option) => !picked.value.includes(option.value))
    .map((option) => ({ label: option.label, onClick: () => (picked.value = [...picked.value, option.value]) })),
)
const remove = (value) => (picked.value = picked.value.filter((item) => item !== value))
</script>

<template>
  <div class="neo-tagfield">
    <span v-for="value in picked" :key="value" class="neo-tag">
      {{ labels.get(value) ?? value }}
      <button type="button" class="neo-tag__cross" :disabled="disabled" :aria-label="__('Remove {0}', [labels.get(value) ?? value])" @click="remove(value)">
        <span class="lucide-x size-3" aria-hidden="true" />
      </button>
    </span>
    <Dropdown v-if="rest.length" :options="rest" align="end">
      <button type="button" class="neo-tagfield__add" :disabled="disabled" :aria-label="addLabel">
        <span class="lucide-plus size-4" aria-hidden="true" />
      </button>
    </Dropdown>
  </div>
</template>
