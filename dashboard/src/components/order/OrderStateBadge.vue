<!-- //// Neoffice — added file (no upstream equivalent). Where an order of a list stands. One its buyer collects in store
     wears the store's icon, its own colours, and says since when it has been waiting for them. -->
<script setup>
import { Badge } from 'frappe-ui'
import StatusBadge from '../StatusBadge.vue'
import { pickupTheme, waitingText } from './pickupView'

defineProps({ state: { type: Object, required: true } })
</script>

<template>
  <StatusBadge v-if="!state.pickup" :status="state.key" :label="state.label" />
  <span v-else class="flex min-w-0 items-center gap-2">
    <Badge class="shrink-0" :label="state.label" :theme="pickupTheme(state.key)" variant="subtle">
      <template #prefix><span class="lucide-store size-3" aria-hidden="true" /></template>
    </Badge>
    <span v-if="waitingText(state.since)" class="truncate text-sm text-ink-gray-5">{{ waitingText(state.since) }}</span>
  </span>
</template>
