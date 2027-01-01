<script setup>
/* //// Neoffice — added file (no upstream equivalent)
 * A day, with an hour when the merchant says one: a day alone is kept and shown without an hour. */
import { computed, ref } from 'vue'
import { DateTimePicker } from 'frappe-ui'
import { DAY_FORMAT } from '../../data/neoGiftCards'
import { __ } from '../../data/translation'

const props = defineProps({
  modelValue: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'change'])

// No comma before the hour: the picker would refuse a day typed alone, the way it shows it.
const MOMENT_FORMAT = `${DAY_FORMAT} HH:mm`
// The picker gives a day alone this hour.
const NO_HOUR = ' 00:00:00'

const isOpen = ref(false)
const format = computed(() =>
  isOpen.value || props.modelValue.includes(' ') ? MOMENT_FORMAT : DAY_FORMAT,
)

// The day comes before the hour: a moment being picked is settled once the calendar closes.
let settled = props.modelValue
let picked = props.modelValue
function pick(value) {
  picked = (value ?? '').replace(NO_HOUR, '')
  emit('update:modelValue', picked)
  if (!isOpen.value) settle()
}
function settle() {
  if (picked === settled) return
  settled = picked
  emit('change', picked)
}
function onOpen(open) {
  isOpen.value = open
  if (open) settled = picked = props.modelValue
  else settle()
}
</script>

<template>
  <DateTimePicker
    :model-value="modelValue"
    :format="format"
    :placeholder="__('Day and time')"
    :disabled="disabled"
    @update:model-value="pick"
    @update:open="onOpen"
  />
</template>
