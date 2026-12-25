<!-- //// Neoffice — added file (no upstream equivalent). While a discount for an early payment runs, the two amounts the
     buyer may have sent, one click each; nothing otherwise. Drawn above the amount by dashboard/sharedWords.js. -->
<script setup>
import { computed, useId } from 'vue'
import { fullMoney } from '../../data/format'
import { __ } from '../../data/translation'
import { amountChoices } from './earlyDiscount'

const props = defineProps({
  order: { type: Object, required: true },
  disabled: { type: Boolean, default: false },
})
const amount = defineModel({ type: [String, Number], default: '' })
const choices = computed(() => amountChoices(props.order))
const name = useId()
</script>

<template>
  <div v-if="choices.length" class="neo-picks" role="radiogroup" :aria-label="__('Amount received', null, 'Early payment')">
    <label v-for="choice in choices" :key="choice.amount" class="neo-pick">
      <input
        type="radio"
        :name="name"
        :checked="Number(amount) === choice.amount"
        :disabled="disabled || choice.refused"
        @change="amount = String(choice.amount)"
      />
      <span class="min-w-0 flex-1">
        <span class="neo-pick__name">{{ choice.name }}</span>
        <span v-if="choice.until" class="neo-line__meta block">{{ choice.until }}</span>
      </span>
      <span class="neo-pick__price">{{ fullMoney(choice.amount, order.currency) }}</span>
    </label>
  </div>
</template>
