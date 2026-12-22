<script setup>
import { initialOf } from '../data/format' //// Neoffice

defineProps({
  image: { type: String, default: null },
  //// Neoffice — with no photo, its initial in the display face stands in (design board 05), instead of upstream's picture icon.
  name: { type: String, default: '' },
  size: { type: String, default: 'size-8' },
})
</script>

<template>
  <img
    v-if="image"
    :src="image"
    class="shrink-0 rounded-4 bg-surface-gray-2 object-cover"
    :class="size"
    alt=""
  />
  <div
    v-else
    class="grid shrink-0 place-content-center rounded-4 bg-surface-gray-2 text-ink-gray-4"
    :class="size"
    aria-hidden="true"
  >
    <!-- //// Neoffice — see `name` -->
    <span v-if="name" class="neo-initial">{{ initialOf(name) }}</span>
    <span v-else class="lucide-image size-4" />
  </div>
</template>
