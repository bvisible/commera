<!-- //// Neoffice — added file (no upstream equivalent): the refund of an order, as it was written in upstream's RefundDialog.vue,
     which now shares the money out between the cards of their own gift card, off here. Theirs stays as it comes, opened by nothing. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, Dialog, toast } from 'frappe-ui'
import { useMethodAction, trySubmit } from '../../data/api'
import { moneyIn } from '../../data/format'
import { __ } from '../../data/translation'
import RefundAmount from '../order/RefundAmount.vue'
import { noTillText } from '../order/pickupView'
import TillPicks from './TillPicks.vue'

const props = defineProps({
  orderId: { type: String, required: true },
  status: { type: Object, default: () => ({}) },
})

// Keep the reviewed receipt and amount fixed for this opening of the dialog.
const status = props.status
const money = (amount) => moneyIn(amount, status.currency, status.precision)

const open = defineModel('open', { type: Boolean, required: true })
const emit = defineEmits(['refresh'])

const refundAction = useMethodAction('commera.api.admin.refunds.create_order_refund')

// //// Neoffice — what goes back, typed or chosen in order/RefundAmount.vue: once a part of the order came back, its price
// and not all the money (came_back, waits: orders/refund_offer.py).
const amount = ref(status.ask_amount ? 0 : (status.came_back ?? status.refundable_amount))
const ready = computed(() => amount.value > 0 && amount.value <= status.refundable_amount)

// //// Neoffice — tills: given back at the counter, the money leaves the till that is open (orders/till.py).
const tills = status.manual ? status.tills : null
// Several drawers and none the server could tell: the merchant says which one the money leaves, or none.
const session = ref(tills?.session ?? null)
// Why no till is offered: none is open, his own does not take this mode, or only other people's are open.
const noTill = () =>
  tills.lacking
    ? __('The till {0} does not take this method: this amount will not be in its day.', [tills.lacking])
    : noTillText(tills.others)
const mustChoose = computed(() => Boolean(tills?.sessions.length) && session.value === null)
const tillParams = () =>
  tills ? { till_session: session.value || undefined, tills_shown: JSON.stringify(tills.sessions.map((entry) => entry.name)) } : {}
// ////

// Block double clicks even before the request enters its loading state.
const refunding = ref(false)

async function refund() {
  if (refunding.value || !status.version || !ready.value || mustChoose.value) return // //// Neoffice — see amount and tills
  refunding.value = true
  try {
    const refunded = await trySubmit(refundAction, {
      order_id: props.orderId,
      amount: amount.value, // //// Neoffice — see amount
      expected_version: status.version,
      ...tillParams(), // //// Neoffice — see tills
    })
    if (!refunded) {
      open.value = false
      emit('refresh')
      return
    }
    const paymentEntry = refundAction.data?.payment_entry
    if (!paymentEntry) return

    open.value = false
    toast.success(__('Refund recorded for {0}', [money(amount.value)]), { // //// Neoffice — see amount
      description: __('Payment Entry {0} created.', [paymentEntry]),
    })
    emit('refresh')
  } finally {
    refunding.value = false
  }
}
</script>

<template>
  <!-- //// Neoffice — sent_by: a provider already gave this money back, Refund only writes it down (orders/sent_refunds.py)
       size: at `sm` the two buttons ran out of the window in French while the refund was written. -->
  <Dialog
    v-model:open="open"
    :title="status.sent_by ? __('Refund already made') : __('Refund this order')"
    size="md"
    :dismissible="!refunding"
  >
    <template #default>
      <div class="space-y-3">
        <!-- //// Neoffice — sent_by, as above -->
        <p v-if="status.warning" class="text-p-base text-ink-amber-7">{{ status.warning }}</p>
        <!-- //// Neoffice — see amount -->
        <RefundAmount v-model:amount="amount" :order-id="orderId" :status="status" :disabled="refunding" />

        <!-- //// Neoffice — see tills -->
        <template v-if="tills && ready">
          <p class="neo-part !mb-0">{{ __('From which till?') }}</p>
          <TillPicks
            v-if="tills.sessions.length"
            v-model:session="session"
            :sessions="tills.sessions"
            :label="__('From which till?')"
            :none="__('None: this amount will not be in the day of a till.')"
            :disabled="refunding"
          />
          <p v-else class="neo-note neo-note--warn m-0">
            <span class="lucide-triangle-alert mt-0.5 size-4 shrink-0" aria-hidden="true" />
            {{ noTill() }}
          </p>
        </template>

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
        <!-- //// Neoffice — sent_by, as above; mustChoose, see tills; no button while everything waits for a credit note -->
        <Button
          v-else-if="status.came_back || !status.waits"
          class="w-full sm:w-auto"
          variant="solid"
          theme="red"
          :label="status.manual ? __('Record refund') : ready ? __('Refund {0}', [money(amount)]) : __('Refund this order')"
          :loading="refunding"
          :disabled="refunding || !status.version || !ready || mustChoose"
          @click="refund"
        />
      </div>
    </template>
  </Dialog>
</template>
