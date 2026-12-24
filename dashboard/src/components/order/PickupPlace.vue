<!-- //// Neoffice — added file (no upstream equivalent). Where an order collected in store waits, until when the place is
     open, and who comes for it. In the rail, where a delivery says its address. -->
<script setup>
import { computed } from 'vue'
import { __ } from '../../data/translation'

const props = defineProps({
  pickup: { type: Object, required: true },
  customer: { type: String, default: '' },
})

const place = computed(() => props.pickup.place)
const isSomeoneElse = computed(() => Boolean(props.pickup.person) && props.pickup.person !== props.customer)
</script>

<template>
  <section class="min-w-0 space-y-2 px-4 py-4" :aria-label="__('Pickup place')">
    <p class="text-sm text-ink-gray-6">{{ __('Pickup place') }}</p>
    <div v-if="place" class="flex items-start gap-2 text-p-sm text-ink-gray-8">
      <span class="lucide-store mt-1 size-3.5 shrink-0 text-ink-gray-5" aria-hidden="true" />
      <p class="min-w-0 break-words">
        <span class="block font-medium text-ink-gray-9">{{ place.title }}</span>
        <span v-for="line in place.lines" :key="line" class="block">{{ line }}</span>
      </p>
    </div>
    <p v-else class="text-p-sm text-ink-gray-6">{{ __('This place is no longer in your stocks.') }}</p>
    <p v-if="place?.hours" class="flex items-center gap-2 text-sm text-ink-gray-6">
      <span class="lucide-clock size-3.5 shrink-0 text-ink-gray-5" aria-hidden="true" />{{ place.hours.now }}
    </p>
    <p v-if="isSomeoneElse || pickup.phone" class="flex items-start gap-2 text-sm text-ink-gray-6">
      <span class="lucide-user mt-0.5 size-3.5 shrink-0 text-ink-gray-5" aria-hidden="true" />
      <span class="min-w-0 break-words">
        {{ __('Collected by {0}', [pickup.person], 'Store pickup') }}
        <template v-if="pickup.phone"> · <a class="whitespace-nowrap tabular-nums hover:underline" :href="`tel:${pickup.phone}`">{{ pickup.phone }}</a></template>
      </span>
    </p>
  </section>
</template>
