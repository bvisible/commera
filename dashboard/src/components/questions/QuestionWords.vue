<!-- //// Neoffice — added file (no upstream equivalent).
     What a visitor or the shop wrote. A long text is folded at six lines: the answer to write under it stays in sight. -->
<script setup>
import { ref } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import { __ } from '../../data/translation'

defineProps({ text: { type: String, required: true } })

const words = ref(null)
const isLong = ref(false)
const isOpen = ref(false)
useResizeObserver(words, () => {
  const element = words.value
  if (element && !isOpen.value) isLong.value = element.scrollHeight > element.clientHeight + 1
})
</script>

<template>
  <div>
    <p ref="words" class="neo-question__words" :class="{ 'line-clamp-6': !isOpen }" dir="auto">{{ text }}</p>
    <button v-if="isLong" type="button" class="neo-link mt-1.5 text-sm-semibold" :aria-expanded="isOpen" @click="isOpen = !isOpen">{{ isOpen ? __('Show less') : __('Read more') }}</button>
  </div>
</template>
