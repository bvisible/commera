<!-- //// Neoffice — added file (no upstream equivalent). A parcel that came back by its return label before its buyer asked for
     anything (design board 12/m4): what it is, and the way to receive it. -->
<script setup>
import { Button } from 'frappe-ui'
import { shortDate } from '../../data/format'
import { __ } from '../../data/translation'
import { receivedText } from '../neo/accountRequest'
import { deliveryLine } from './returnRequest'

defineProps({
  parcel: { type: Object, required: true },
  person: { type: String, required: true },
  canWrite: { type: Boolean, default: false },
  canReceive: { type: Boolean, default: false },
})
defineEmits(['receive', 'write', 'forget'])
</script>

<template>
  <section
    class="overflow-hidden rounded-5 border border-[color:var(--neo-accent-rim)] bg-surface-base"
    :aria-label="__('A parcel of this order came back')"
    data-returned-parcel
  >
    <header class="flex min-h-11 items-center gap-2.5 px-4 py-2">
      <span class="lucide-scan-barcode size-[17px] shrink-0 text-ink-gray-7" aria-hidden="true" />
      <h2 class="min-w-0 flex-1 text-pretty text-base font-semibold text-ink-gray-9">{{ __('A parcel of this order came back') }}</h2>
      <span class="shrink-0 text-sm tabular-nums text-ink-gray-5">{{ receivedText(parcel.back_on) }}</span>
    </header>
    <div class="grid gap-[7px] border-t border-outline-gray-1 px-4 py-3 text-sm text-ink-gray-7">
      <p class="flex items-start gap-2.5">
        <span class="lucide-tag size-4 shrink-0 text-ink-gray-6" aria-hidden="true" />
        <span class="min-w-0">
          {{ __('Return label') }} <strong class="whitespace-nowrap font-medium tabular-nums text-ink-gray-9">{{ parcel.number }}</strong>{{ __(', printed on {0} with delivery note {1}.', [shortDate(parcel.printed_on), parcel.delivery_note], 'Return label') }}
        </span>
      </p>
      <p class="flex items-start gap-2.5">
        <span class="lucide-message-circle size-4 shrink-0 text-ink-gray-6" aria-hidden="true" />
        <span class="min-w-0">{{ __('{0} asked for nothing online: you choose the reason when you receive it.', [person]) }}</span>
      </p>
    </div>
    <footer class="flex flex-wrap items-center justify-end gap-2 border-t border-outline-gray-1 px-4 py-3">
      <p class="min-w-0 flex-[1_1_14rem] text-sm text-ink-gray-6">
        {{ deliveryLine(parcel) }}
        <button type="button" class="neo-textlink" @click="$emit('forget')">{{ __('It is not back') }}</button>
      </p>
      <div class="flex flex-wrap justify-end gap-2">
        <Button v-if="canWrite" :label="__('Write to {0}', [parcel.first_name || person])" variant="subtle" theme="gray" @click="$emit('write')" />
        <Button v-if="canReceive" :label="__('Receive the return')" variant="solid" theme="gray" @click="$emit('receive')" />
        <!-- Neither window takes it (a batch, a delay that is over): the delivery note does. -->
        <Button v-else :label="__('Open in the ERP')" icon-right="lucide-external-link" variant="outline" theme="gray" :href="`/app/delivery-note/${encodeURIComponent(parcel.delivery_note)}`" />
      </div>
    </footer>
  </section>
</template>
