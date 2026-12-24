<!-- //// Neoffice — added file (no upstream equivalent) -->
<script setup>
import { useAdminRead } from '../../data/api'

// What a wholesale price list leaves unpriced is what its buyers cannot order: said where the list is chosen.
const props = defineProps({ priceList: { type: String, default: '' } })
const priceGap = useAdminRead('b2b.get_wholesale_price_gap', {
  params: () => ({ price_list: props.priceList }),
  refetch: true,
  quiet: true,
})
</script>

<template>
  <p v-if="priceGap.data?.unpriced" class="mt-1 text-p-sm text-ink-amber-7">
    {{ __('{0} of {1} products have no price on this list: wholesale buyers see “Price on request” and cannot order them.', [priceGap.data.unpriced, priceGap.data.total]) }}
  </p>
</template>
