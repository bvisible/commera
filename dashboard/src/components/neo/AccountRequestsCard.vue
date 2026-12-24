<!-- //// Neoffice — added file (no upstream equivalent).
     « Requests waiting » of Settings → Wholesale (boards s-carte and s-eteint): the latest ones, then the way to all of them. -->
<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { Button } from 'frappe-ui'
import { originOf, sayReceived } from './accountRequest'
import { count } from '../../data/format'
import { __ } from '../../data/translation'

const SHOWN = 5

const props = defineProps({
  requests: { type: Array, required: true },
  sentence: { type: String, default: '' },
})
const emit = defineEmits(['pick'])
const router = useRouter()
const shown = computed(() => props.requests.slice(0, SHOWN))
const metaOf = (row) => [originOf(row.origin), row.received && sayReceived(row.received), row.shop].filter(Boolean).join(' · ')
</script>

<template>
  <section class="neo-card neo-card--warn">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="neo-card__title">{{ __('Requests waiting') }}</h3>
      <span class="neo-pill neo-pill--warn">{{ __('{0} to answer', [count(requests.length)]) }}</span>
    </div>
    <p v-if="sentence" class="neo-help m-0 mb-2">{{ sentence }}</p>
    <div v-for="row in shown" :key="row.key" class="neo-row">
      <div class="min-w-0 flex-1">
        <p class="neo-line__name m-0 break-words" dir="auto">{{ row.title }}</p>
        <p class="neo-line__meta m-0">{{ metaOf(row) }}</p>
      </div>
      <Button variant="outline" :label="__('See the request')" @click="emit('pick', row.key)" />
    </div>
    <div class="neo-row">
      <button type="button" class="neo-textlink" @click="router.push('/customers?tab=b2b_pending')">{{ __('All the requests') }} →</button>
    </div>
  </section>
</template>
