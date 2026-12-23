<script setup>
//// Neoffice — computed, TextInput and symbolFor: see ask_amount
import { computed, ref } from 'vue'
import { Button, Dialog, TextInput, toast } from 'frappe-ui'
import { useMethodAction, trySubmit } from '../data/api'
import { moneyIn, symbolFor } from '../data/format' // //// Neoffice — see ask_amount
import { __ } from '../data/translation'

const props = defineProps({
  orderId: { type: String, required: true },
  status: { type: Object, default: () => ({}) },
})

// Keep the reviewed receipt and amount fixed for this opening of the dialog.
const status = props.status
const money = (amount) => moneyIn(amount, status.currency, status.precision)

const open = defineModel('open', { type: Boolean, required: true })
const emit = defineEmits(['refresh'])

const refundAction = useMethodAction('commera.api.orders.create_refund_payment_entry')

// //// Neoffice — ask_amount: the provider gave money back without saying how much, who read it there writes it.
const typed = ref('')
const amount = computed(() => (status.ask_amount ? Number(typed.value) : status.refundable_amount))
const ready = computed(() => !status.ask_amount || (amount.value > 0 && amount.value <= status.refundable_amount))

// Block double clicks even before the request enters its loading state.
const refunding = ref(false)

async function refund() {
  if (refunding.value || !status.version || !ready.value) return // //// Neoffice — see ask_amount
  refunding.value = true
  try {
    const refunded = await trySubmit(refundAction, {
      order_id: props.orderId,
      amount: amount.value, // //// Neoffice — see ask_amount
      expected_version: status.version,
    })
    if (!refunded) {
      open.value = false
      emit('refresh')
      return
    }
    const paymentEntry = refundAction.data
    if (!paymentEntry) return

    open.value = false
    toast.success(__('Refund recorded for {0}', [money(amount.value)]), { // //// Neoffice — see ask_amount
      description: __('Payment Entry {0} created.', [paymentEntry]),
    })
    emit('refresh')
  } finally {
    refunding.value = false
  }
}
</script>

<template>
  <!-- //// Neoffice — sent_by: a provider already gave this money back, Refund only writes it down (orders/sent_refunds.py) -->
  <Dialog
    v-model:open="open"
    :title="status.sent_by ? __('Refund already made') : __('Refund this order')"
    size="sm"
    :dismissible="!refunding"
  >
    <template #default>
      <div class="space-y-3">
        <!-- //// Neoffice — sent_by, as above -->
        <p v-if="status.warning" class="text-p-base text-ink-amber-7">{{ status.warning }}</p>
        <!-- //// Neoffice — ask_amount, see above -->
        <template v-if="status.ask_amount">
          <p class="text-p-base text-ink-gray-7">
            {{
              __('{0} gave money back to the customer without saying how much. Read the amount there and write it here: nothing is sent.', [
                __(status.sent_by),
              ])
            }}
          </p>
          <TextInput v-model="typed" type="number" min="0" :max="status.refundable_amount" :disabled="refunding" :label="__('Amount given back')">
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
        <p v-else class="text-p-base text-ink-gray-7">
          {{
            status.manual
              ? __('Only record this after returning {0} to the customer for {1}. This action does not send money or change stock.', [money(status.refundable_amount), orderId])
              : __('{0} goes back to the customer on {1}, the same way they paid. This cannot be undone from here.', [money(status.refundable_amount), orderId])
          }}
        </p>

        <!-- //// Neoffice — sent_by: this total already counts it -->
        <p v-if="status.amount_refunded && !status.sent_by" class="text-p-sm text-ink-gray-5">
          {{ __('{0} has already been refunded on this order.', [money(status.amount_refunded)]) }}
        </p>

        <p v-if="status.only_charges" class="text-p-sm text-ink-gray-5">
          {{ __('The goods are already fully refunded. Only shipping and other charges are left.') }}
        </p>
      </div>
    </template>

    <template #actions>
      <!-- Stacked on a phone, side by side from sm up; the money-moving button is
           never the one under a stray thumb at the top. -->
      <div class="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <!-- //// Neoffice — sent_by: no payment left to keep, and nothing that cannot be undone -->
        <Button class="w-full sm:w-auto" :label="status.sent_by ? __('Cancel') : __('Keep the payment')" :disabled="refunding" @click="open = false" />
        <Button
          v-if="status.sent_by"
          class="w-full sm:w-auto"
          variant="solid"
          :label="__('Write it in the books')"
          :loading="refunding"
          :disabled="refunding || !status.version || !ready"
          @click="refund"
        />
        <!-- //// Neoffice — sent_by, as above -->
        <Button
          v-else
          class="w-full sm:w-auto"
          variant="solid"
          theme="red"
          :label="status.manual ? __('Record refund') : __('Refund {0}', [money(status.refundable_amount)])"
          :loading="refunding"
          :disabled="refunding || !status.version"
          @click="refund"
        />
      </div>
    </template>
  </Dialog>
</template>
