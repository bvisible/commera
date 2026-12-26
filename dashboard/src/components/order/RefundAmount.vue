<!-- //// Neoffice — added file (no upstream equivalent). What the refund window says goes back, and the choice of it once a
     part of the order came back (orders/refund_offer.py): the credit note first, all the money only when it is chosen. -->
<script setup>
import { ref, useId, watch } from 'vue'
import { TextInput } from 'frappe-ui'
import { moneyIn, symbolFor } from '../../data/format'
import { __ } from '../../data/translation'

const props = defineProps({
  orderId: { type: String, required: true },
  status: { type: Object, required: true },
  disabled: { type: Boolean, default: false },
})
// Zero until it is typed or chosen: the window gives nothing back then.
const amount = defineModel('amount', { type: Number, required: true })

const status = props.status
const money = (value) => moneyIn(value, status.currency, status.precision)
const name = useId()

// ask_amount: the provider gave money back without saying how much, who read it there writes it.
const typed = ref('')
watch(typed, () => (amount.value = Number(typed.value) || 0))

const asks = 'came_back' in status
const begun = status.amount_refunded || !status.came_back
const whole = begun ? __('All the rest of the order: {0}', [money(status.refundable_amount)]) : __('The whole order: {0}', [money(status.refundable_amount)])
const choices = [
  status.came_back && {
    amount: status.came_back,
    name: __('The credit note: {0}', [money(status.came_back)]),
    note: __('The price of what came back, or the discount you gave.'),
  },
  !status.waits && {
    amount: status.refundable_amount,
    name: whole,
    note: __('The customer keeps what did not come back, and is refunded for it too.'),
  },
].filter(Boolean)
</script>

<template>
  <template v-if="status.ask_amount">
    <p class="text-p-base text-ink-gray-7">
      {{
        __('{0} gave money back to the customer without saying how much. Read the amount there and write it here: nothing is sent.', [
          __(status.sent_by),
        ])
      }}
    </p>
    <TextInput v-model="typed" type="number" min="0" :max="status.refundable_amount" :disabled="disabled" :label="__('Amount given back')">
      <template #prefix>
        <span class="text-base text-ink-gray-5">{{ symbolFor(status.currency) }}</span>
      </template>
    </TextInput>
    <p class="text-p-sm text-ink-gray-5">{{ __('{0} at most.', [money(status.refundable_amount)]) }}</p>
  </template>
  <p v-else-if="status.sent_by" class="text-p-base text-ink-gray-7">
    {{
      __('{0} already gave {1} back to the customer. This writes it in the books: nothing is sent.', [
        __(status.sent_by),
        money(status.refundable_amount),
      ])
    }}
  </p>
  <template v-else>
    <div v-if="asks && choices.length" class="neo-picks" role="radiogroup" :aria-label="__('Refund this order')">
      <label v-for="choice in choices" :key="choice.amount" class="neo-pick">
        <input type="radio" :name="name" :checked="amount === choice.amount" :disabled="disabled" @change="amount = choice.amount" />
        <span class="min-w-0 flex-1">
          <span class="neo-pick__name">{{ choice.name }}</span>
          <span class="neo-line__meta block">{{ choice.note }}</span>
        </span>
      </label>
    </div>
    <p v-if="amount" class="text-p-base text-ink-gray-7">
      {{
        status.manual
          ? __('Only record this after returning {0} to the customer for {1}. This action does not send money or change stock.', [money(amount), orderId])
          : __('{0} goes back to the customer on {1}, the same way they paid. This cannot be undone from here.', [money(amount), orderId])
      }}
    </p>
    <p v-if="status.waits" class="neo-note neo-note--warn m-0">
      <span class="lucide-triangle-alert mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>{{ __('{0} can still be given back.', [money(status.refundable_amount - status.came_back)]) }} {{ status.waits }}</span>
    </p>
  </template>
</template>
