<!-- //// Neoffice — added file (no upstream equivalent). The open tills money taken or given back at the counter can go
     through (orders/till.py). `none`: the words of the choice that leaves it out of every till's day. -->
<script setup>
import { useId } from 'vue'
import { whenTime } from '../order/fulfilmentView'
import { __ } from '../../data/translation'

defineProps({
  sessions: { type: Array, required: true },
  label: { type: String, required: true },
  none: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})
// `null`: nothing chosen yet, which is not the same as `none`.
const session = defineModel('session', { type: String, default: null })
const name = useId()
</script>

<template>
  <div class="neo-picks" role="radiogroup" :aria-label="label">
    <label v-for="entry in sessions" :key="entry.name" class="neo-pick">
      <input v-model="session" type="radio" :name="name" :value="entry.name" :disabled="disabled" />
      <span class="min-w-0 flex-1">
        <span class="neo-pick__name">
          {{ entry.till }}
          <span v-if="entry.is_mine" class="neo-pill neo-pill--muted">{{ __('Your session', null, 'A till') }}</span>
        </span>
        <span class="neo-line__meta block">{{ __('{0} · open since {1}', [entry.cashier, whenTime(entry.opened_at)], 'A till') }}</span>
      </span>
    </label>
    <label v-if="none" class="neo-pick">
      <input v-model="session" type="radio" :name="name" value="" :disabled="disabled" />
      <span class="min-w-0 flex-1">{{ none }}</span>
    </label>
  </div>
</template>
