<!-- //// Neoffice — added file (no upstream equivalent).
     The opening card of a settings tab (design board 07c, readme §6.19): its name, one sentence, and up to three figures. -->
<script setup>
defineProps({
  title: { type: String, required: true },
  sentence: { type: String, required: true },
  figures: { type: Array, default: () => [] },
})
</script>

<template>
  <section class="neo-banner">
    <div class="neo-banner__text">
      <h2 class="neo-banner__title">{{ title }}</h2>
      <p class="neo-banner__sentence">{{ sentence }}</p>
    </div>
    <div v-if="$slots.default" class="flex flex-none items-center"><slot /></div>
    <div v-if="figures.length" class="neo-banner__figures">
      <div v-for="figure in figures" :key="figure.label" class="neo-figure">
        <span class="neo-figure__number">{{ figure.value }}</span>
        <span class="neo-eyebrow">{{ figure.label }}</span>
      </div>
    </div>
  </section>
</template>
