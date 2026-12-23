<!-- //// Neoffice — added file (no upstream equivalent).
     How much of something is left or done, as a bar. The figure is always written beside it. -->
<script setup>
defineProps({
  // In percent.
  share: { type: Number, required: true },
})
</script>

<template>
  <svg class="neo-meter" aria-hidden="true"><rect class="neo-meter__fill" height="100%" rx="4" :width="`${share}%`" /></svg>
</template>
