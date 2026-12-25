<!-- //// Neoffice — added file (no upstream equivalent).
     A cancelled order whose money nobody has sent back (orders/money_to_give_back.py): how much, to whom, and the button that
     records it. It goes once the money is given back. -->
<script setup>
import { Button } from 'frappe-ui'
import { fullMoney } from '../../data/format'
import { __ } from '../../data/translation'

defineProps({
  amount: { type: Number, required: true },
  currency: { type: String, default: undefined },
  customer: { type: String, default: '' },
  // A payment out the accountant wrote in the ERP, which names no order.
  payout: { type: String, default: '' },
})
defineEmits(['refund'])
</script>

<template>
  <div role="status" class="neo-note neo-note--warn neo-note--act" data-money-to-give-back>
    <span class="lucide-triangle-alert size-4 shrink-0" aria-hidden="true" />
    <p>
      {{ __('This order is cancelled: {0} to give back to {1}.', [fullMoney(amount, currency), customer]) }}
      <template v-if="payout">{{ __('{0} may already have given it back: reconcile it in ERPNext.', [payout]) }}</template>
    </p>
    <Button :label="__('Refund')" @click="$emit('refund')" />
  </div>
</template>
