<!-- //// Neoffice — added file (no upstream equivalent).
     A part of the settings window the fork draws (shops, payments, delivery, wholesale): the window's own head and scrolling
     body, as upstream's parts have, so every part of it reads the same. Its figures are one quiet line under the head. -->
<script setup>
import { SettingsBody, SettingsHeader } from 'frappe-ui'

defineProps({
  title: { type: String, required: true },
  sentence: { type: String, required: true },
  figures: { type: Array, default: () => [] },
})
</script>

<template>
  <SettingsHeader :title="title" :description="sentence">
    <template v-if="$slots.actions" #actions><slot name="actions" /></template>
  </SettingsHeader>
  <SettingsBody>
    <div class="flex flex-col gap-4 pt-4">
      <p v-if="figures.length" class="neo-figures">
        <span v-for="figure in figures" :key="figure.label"><strong>{{ figure.value }}</strong> {{ figure.label }}</span>
      </p>
      <slot />
    </div>
  </SettingsBody>
</template>
