<!-- //// Neoffice — added file (no upstream equivalent).
     The handle of a row that is dragged; the arrow keys move it too. -->
<script setup>
import { nextTick, ref } from 'vue'
import { movedRow } from '../../data/productSheet'

const props = defineProps({
  index: { type: Number, required: true },
  label: { type: String, default: '' },
})
const rows = defineModel({ type: Array, required: true })
const handle = ref(null)

async function shift(offset) {
  rows.value = movedRow(rows.value, props.index, offset)
  await nextTick()
  handle.value?.focus()
}
</script>

<template>
  <button
    ref="handle"
    type="button"
    data-drag-handle
    class="grid h-7 w-6 shrink-0 cursor-grab touch-none place-content-center rounded-4 text-ink-gray-5 hover:bg-surface-gray-2 active:cursor-grabbing"
    :aria-label="__('Move {0}', [label])"
    :title="__('Drag to reorder, or use the arrow keys.')"
    @keydown.up.prevent="shift(-1)"
    @keydown.down.prevent="shift(1)"
  >
    <span class="lucide-grip-vertical size-4" aria-hidden="true" />
  </button>
</template>
