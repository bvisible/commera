<!-- //// Neoffice — added file (no upstream equivalent). The return label that leaves with a parcel (design board 12/m3). -->
<script setup>
import { computed } from 'vue'
import { labelText } from './parcelPapers'
import { useParcelPapers } from './returnSheet'

const props = defineProps({ pkg: { type: Object, required: true } })
const papers = useParcelPapers()
const label = computed(() => papers?.labelOf(props.pkg.id))
</script>

<template>
  <p v-if="label" class="flex items-start gap-2.5 border-t border-outline-gray-1 px-4 py-2.5 text-sm text-ink-gray-7" data-return-label>
    <span class="lucide-rotate-ccw mt-px size-4 shrink-0 text-ink-gray-6" aria-hidden="true" />
    <span class="min-w-0">
      {{ labelText(label) }}<template v-if="label.number"> · <strong class="whitespace-nowrap font-medium tabular-nums text-ink-gray-9">{{ label.number }}</strong></template>
    </span>
  </p>
</template>
