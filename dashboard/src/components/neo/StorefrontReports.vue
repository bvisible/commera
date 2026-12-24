<!-- //// Neoffice — added file (no upstream equivalent).
     What the Storefront report shows of ours under the visits: the carts, and how ready the products are for Google. -->
<script setup>
import CartReport from './CartReport.vue'
import GoogleReadyCard from './GoogleReadyCard.vue'
import { canPublish } from '../../data/boot'

defineProps({ range: { type: String, required: true } })
const shop = defineModel('shop', { type: String, default: '' })
</script>

<template>
  <div>
    <CartReport v-model:shop="shop" :range="range" />
    <GoogleReadyCard v-if="canPublish" class="mt-6" />
  </div>
</template>
