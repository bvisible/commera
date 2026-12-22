<script setup>
//// Neoffice — draws its own frame (upstream delegates to FormSection, which the storefront pages keep): the design system's
//// card, its title in Forum and no line under it (design board 04).

defineProps({
  title: { type: String, default: '' },
  hint: { type: String, default: '' },
})
</script>

<!-- //// Neoffice — 16px at the sides: the rows inside run their rules to the edge by -mx-4. -->
<template>
  <section class="neo-card scroll-mt-4 !px-4">
    <div v-if="title || $slots.actions" class="flex flex-wrap items-center justify-between gap-2">
      <div v-if="title" class="min-w-0">
        <h2 class="neo-card__title !m-0">{{ title }}</h2>
        <p v-if="hint" class="neo-help m-0 mt-0.5">{{ hint }}</p>
      </div>
      <div v-if="$slots.actions" class="flex shrink-0 items-center gap-1.5">
        <slot name="actions" />
      </div>
    </div>
    <div v-if="$slots.default" :class="{ 'mt-3': title || $slots.actions }">
      <slot />
    </div>
  </section>
</template>
