<!-- //// Neoffice — added file (no upstream equivalent).
     On the page of a product just taken from Neoffice's items: what is left to do before it goes online, and the way to the next one. -->
<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { openTakeItems } from '../../data/takeItems'
import { __ } from '../../data/translation'

const props = defineProps({ product: { type: Object, required: true } })

const route = useRoute()
const isTaken = computed(() => route.query.from === 'neoffice' && props.product.status !== 'archived')
const hasPhoto = computed(() => props.product.variants.some((variant) => variant.images.length))
</script>

<template>
  <div v-if="isTaken" role="status" class="mb-3.5 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-6 bg-surface-gray-1 p-3">
    <span class="lucide-package-check size-4 shrink-0 text-ink-gray-7" aria-hidden="true" />
    <p class="m-0 min-w-0 flex-1 basis-60 text-p-base text-ink-gray-8">
      <span class="font-semibold">{{ __('Taken from Neoffice.') }}</span>
      {{ hasPhoto ? __('Read its text, then put it online.') : __('Add a photo and a text, then put it online.') }}
    </p>
    <button type="button" class="neo-link shrink-0" @click="openTakeItems">{{ __('Take another item') }}</button>
  </div>
</template>
