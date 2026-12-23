<!-- //// Neoffice — added file (no upstream equivalent).
     The medal of a level: the metal the server gives, a star, hollow while the level is not reached. -->
<script setup>
import { computed, useId } from 'vue'

const props = defineProps({ color: { type: String, required: true }, reached: { type: Boolean, default: true } })

const id = useId()
const light = computed(() => `color-mix(in srgb, ${props.color} 48%, white)`)
const deep = computed(() => `color-mix(in srgb, ${props.color} 72%, black)`)
</script>

<template>
  <svg class="neo-medal" viewBox="0 0 48 48" aria-hidden="true">
    <template v-if="reached">
      <defs>
        <linearGradient :id="`${id}-rim`" x1="0.2" y1="0" x2="0.8" y2="1">
          <stop offset="0" :stop-color="light" />
          <stop offset="0.48" :stop-color="color" />
          <stop offset="1" :stop-color="deep" />
        </linearGradient>
        <linearGradient :id="`${id}-face`" x1="0.8" y1="1" x2="0.2" y2="0">
          <stop offset="0" :stop-color="light" />
          <stop offset="0.6" :stop-color="color" />
          <stop offset="1" :stop-color="deep" />
        </linearGradient>
      </defs>
      <circle cx="24" cy="24" r="24" :fill="`url(#${id}-rim)`" />
      <circle cx="24" cy="24" r="18.96" :fill="`url(#${id}-face)`" />
    </template>
    <circle v-else class="neo-medal__ring" cx="24" cy="24" r="22.6" />
    <path :class="reached ? 'neo-medal__star' : 'neo-medal__star--off'" d="M24 12.6l3.5 7.2 7.9 1.1-5.7 5.5 1.4 7.9L24 30.5l-7.1 3.8 1.4-7.9-5.7-5.5 7.9-1.1z" />
  </svg>
</template>
