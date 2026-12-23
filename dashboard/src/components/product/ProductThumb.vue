<!-- //// Neoffice — added file (no upstream equivalent): the small photo of a product on its line. -->
<script setup>
defineProps({ src: { type: String, default: '' } })
</script>

<template>
  <span class="grid size-8 shrink-0 place-content-center overflow-hidden rounded-4 bg-surface-gray-2" aria-hidden="true">
    <img v-if="src" :src="src" alt="" loading="lazy" class="size-8 object-cover" />
    <span v-else class="lucide-image size-4 text-ink-gray-5" />
  </span>
</template>
