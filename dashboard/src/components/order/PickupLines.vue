<!-- //// Neoffice — added file (no upstream equivalent). The goods set aside or handed over, in the windows of an order
     collected in store: the picture, the name, a word under it, how many. -->
<script setup>
import Thumb from '../Thumb.vue'
import { count } from '../../data/format'

// Each line: `key`, `item` (as orders.get_order gives it), `qty`, and `note` with `isShort` when the place lacks some.
defineProps({ lines: { type: Array, required: true } })

const optionOf = (item) => [item.option, item.size].filter(Boolean).join(' · ')
</script>

<template>
  <ul class="m-0 list-none divide-y divide-outline-gray-1 rounded-5 border border-outline-gray-2 p-0">
    <li v-for="line in lines" :key="line.key" class="flex items-center gap-3 px-4 py-2.5">
      <Thumb :image="line.item.image" size="size-10" />
      <div class="min-w-0 flex-1">
        <p class="line-clamp-2 text-pretty text-base text-ink-gray-9">{{ line.item.title }}</p>
        <p v-if="optionOf(line.item)" class="mt-0.5 truncate text-sm text-ink-gray-6">{{ optionOf(line.item) }}</p>
        <p v-if="line.note" class="mt-0.5 text-sm" :class="line.isShort ? 'text-ink-red-4' : 'text-ink-gray-6'">{{ line.note }}</p>
      </div>
      <span class="shrink-0 text-base tabular-nums text-ink-gray-8">× {{ count(line.qty) }}</span>
    </li>
  </ul>
</template>
