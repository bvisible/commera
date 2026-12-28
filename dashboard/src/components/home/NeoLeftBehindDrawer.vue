<!-- //// Neoffice — added file (no upstream equivalent): what the takeover left to do, opened from Home's card -->
<script setup>
import { onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import NeoDrawer from '../neo/NeoDrawer.vue'
import NeoLeftBehind from './NeoLeftBehind.vue'
import { isLeftBehindOpen, settlingRoute, titleLeftBehind } from '../../data/leftBehind'
import { __ } from '../../data/translation'

const props = defineProps({ lines: { type: Array, required: true } })
const router = useRouter()

function settle(line) {
  isLeftBehindOpen.value = false
  router.push(settlingRoute(line))
}
onBeforeUnmount(() => (isLeftBehindOpen.value = false))
</script>

<template>
  <NeoDrawer v-model:open="isLeftBehindOpen" :eyebrow="__('Your former shop')" :title="titleLeftBehind(props.lines)">
    <NeoLeftBehind :lines="props.lines" leads @settle="settle" />
    <template #rail>
      <p class="neo-help m-0 pe-8">{{ __('What you settle leaves this list by itself. Dismiss the card on the home page once you have read the rest.') }}</p>
    </template>
  </NeoDrawer>
</template>
