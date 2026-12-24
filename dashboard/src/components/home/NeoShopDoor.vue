<!-- //// Neoffice — added file (no upstream equivalent).
     Home's buttons that close the shop and open it again (design board 10, b2 and b4), before the takeover as after it. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, toast } from 'frappe-ui'
import CloseShopDialog from '../neo/CloseShopDialog.vue'
import { areAllClosed, isClosedByItsSite } from '../../data/closure'
import { errorMessage } from '../../data/errors'
import { callClosure, callShops } from '../../data/shops'
import { __ } from '../../data/translation'

const props = defineProps({
  // get_closure; until it is read, what the page came with, and nothing to press.
  closure: { type: Object, required: true },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['change'])

const isAsking = ref(false)
const isOpening = ref(false)
const closed = computed(() => props.closure.closed)
const openLabel = computed(() => {
  if (isClosedByItsSite(closed.value)) return __('Put the website online')
  return areAllClosed(props.closure) ? __('Open the shops again') : __('Open the shop again')
})

async function openAgain() {
  isOpening.value = true
  // All of them were closed together: they open together.
  const { error } = isClosedByItsSite(closed.value)
    ? await callShops('put_site_online', { shop: props.closure.shop })
    : await callClosure('open_shop', { shop: closed.value.by === 'every_shop' ? null : props.closure.shop })
  isOpening.value = false
  if (error) return toast.error(errorMessage(error))
  emit('change')
}
</script>

<template>
  <template v-if="closure.can_change">
    <template v-if="closed">
      <Button
        variant="solid"
        size="md"
        :label="openLabel"
        :loading="isOpening"
        :disabled="disabled"
        @click="openAgain"
      />
      <Button v-if="!isClosedByItsSite(closed)" variant="ghost" size="md" :label="__('Change the message')" :disabled="disabled" @click="isAsking = true" />
    </template>
    <Button v-else variant="ghost" size="md" icon-left="lucide-lock" :label="__('Close the shop')" :disabled="disabled" @click="isAsking = true" />
    <CloseShopDialog v-model:open="isAsking" :closure="closure" @change="emit('change')" />
  </template>
</template>
