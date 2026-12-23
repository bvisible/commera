<!-- //// Neoffice — added file (no upstream equivalent).
     The line of Google Merchant in Settings → Analytics & pixels (design board 28): what Google got, and its switch. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Switch, toast } from 'frappe-ui'
import IntegrationLogo from '../integrations/IntegrationLogo.vue'
import { count } from '../../data/format'
import { loadMerchant, merchant, merchantError, saveMerchant, useFeedCounts } from '../../data/googleMerchant'
import { __ } from '../../data/translation'

const props = defineProps({ active: { type: Boolean, default: false } })
const emit = defineEmits(['configure'])

const NAME = 'Google Merchant'

watch(() => props.active, (isActive) => isActive && loadMerchant(), { immediate: true })

// Counting reads the whole catalogue: only for a feed that is on.
const counts = useFeedCounts({ immediate: false })
watch(
  () => props.active && Boolean(merchant.value?.on),
  (isRead) => isRead && counts.reload(),
  { immediate: true },
)
const figures = computed(() =>
  merchant.value?.on && counts.data ? __('{0} sent · {1} left out', [count(counts.data.sent), count(counts.data.left_out)]) : '',
)

const busy = ref(false)
async function toggle(on) {
  busy.value = true
  if (await saveMerchant('save_google_merchant', { on: on ? 1 : 0 })) {
    toast.success(__('{0} saved', [NAME]))
    // A feed just switched on is of no use before its address is given to Google: its page says how.
    if (on) emit('configure')
  }
  busy.value = false
}
</script>

<template>
  <div v-if="!merchantError" class="flex flex-wrap items-center gap-x-3 gap-y-2 py-5">
    <IntegrationLogo slug="google_merchant" :label="NAME" size="sm" />
    <div class="min-w-0 flex-1 basis-40">
      <p class="text-base text-ink-gray-8">{{ NAME }}</p>
      <p class="text-sm text-ink-gray-5">{{ __('Your products in Google Shopping.') }}</p>
    </div>
    <div class="ms-auto flex shrink-0 items-center gap-3">
      <span v-if="figures" class="text-sm tabular-nums text-ink-gray-5">{{ figures }}</span>
      <Button :label="__('Configure')" :disabled="!merchant" @click="emit('configure')" />
      <Switch size="sm" :aria-label="__('Give the products to Google')" :model-value="Boolean(merchant?.on)" :disabled="!merchant || busy" @update:model-value="toggle" />
    </div>
  </div>
</template>
