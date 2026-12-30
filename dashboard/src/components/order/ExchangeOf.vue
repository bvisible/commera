<!-- //// Neoffice — added file (no upstream equivalent). The order of an exchange says which order it replaces an item of. -->
<script setup>
import { __ } from '../../data/translation'
import { orderRoute } from '../../ia/routes'

defineProps({
  order: { type: String, required: true },
  // What the buyer owes for it: an exchange closed after the item had left is an order to be paid.
  due: { type: Number, default: 0 },
})
</script>

<template>
  <p class="flex items-center gap-2 text-sm text-ink-gray-6">
    <span class="lucide-refresh-cw size-4 shrink-0" aria-hidden="true" />
    <span class="min-w-0">
      <RouterLink :to="orderRoute(order)" class="font-medium text-ink-gray-9 underline decoration-outline-gray-3 underline-offset-2 hover:decoration-ink-gray-8">
        {{ __('Exchange of order {0}', [order]) }}
      </RouterLink>
      <!-- The space is written: Vue drops one that a line break ends. -->
      <template v-if="!due">{{ ' · ' + __('nothing to pay') }}</template>
    </span>
  </p>
</template>
