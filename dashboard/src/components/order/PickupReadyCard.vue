<!-- //// Neoffice — added file (no upstream equivalent). What waits for its buyer at the pickup place, or what they took
     (PackageCard.vue is a parcel: a carrier, a label, a tracking number). -->
<script setup>
import { computed } from 'vue'
import { Button, Dropdown } from 'frappe-ui'
import FulfilmentItemRow from './FulfilmentItemRow.vue'
import { sumLinesUnits, unitsLabel, whenTime } from './fulfilmentView'
import { erpnextLink } from '../../data/erpnext'
import { __ } from '../../data/translation'
import { usePageQuery } from '../../utils/pageWidth'

const props = defineProps({
  currency: { type: String, default: undefined },
  pkg: { type: Object, required: true },
  pickup: { type: Object, required: true },
  itemsByDetail: { type: Object, required: true },
  busyAction: { type: String, default: null },
})
const emit = defineEmits(['hand-over', 'resend', 'undo-ready', 'undo-handover', 'print-packing-slip'])

const isPhone = usePageQuery('(max-width: 639px)')
const buttonSize = computed(() => (isPhone.value ? 'lg' : 'sm'))
const isWaiting = computed(() => props.pkg.status === 'in_progress')
const headingId = computed(() => `pickup-${props.pkg.no}-title`)
const title = computed(() =>
  isWaiting.value ? __('Ready for pickup', null, 'Store pickup') : __('Collected', null, 'Store pickup'),
)
const detail = computed(() => {
  const units = unitsLabel(sumLinesUnits(props.pkg.lines))
  if (!isWaiting.value) return `${units} · ${whenTime(props.pkg.delivered_at || props.pkg.fulfilled_at || props.pkg.created_at)}`
  const place = props.pickup.place?.title
  const parts = [units, __('since {0}', [whenTime(props.pkg.created_at)], 'Store pickup')]
  if (place) parts.push(__('waiting at {0}', [place], 'Store pickup'))
  return parts.join(' · ')
})
const keptAt = computed(() => (isWaiting.value && props.pickup.place ? __('Kept at {0}', [props.pickup.place.title], 'Store pickup') : ''))
const canResend = computed(() => Boolean(props.pickup.email && props.pickup.email_is_on))

const menu = computed(() => [
  {
    group: __('Actions'),
    hideLabel: true,
    options: [
      { label: __('Print packing slip'), icon: 'lucide-file-text', onClick: () => emit('print-packing-slip', props.pkg.id) },
      {
        label: __('Open in ERPNext'),
        icon: 'lucide-external-link',
        onClick: () => window.open(erpnextLink('Delivery Note', props.pkg.id), '_blank', 'noopener'),
      },
    ],
  },
  {
    group: __('Undo'),
    hideLabel: true,
    options: [
      isWaiting.value
        ? { label: __('No longer ready', null, 'Store pickup'), icon: 'lucide-undo-2', theme: 'red', onClick: () => emit('undo-ready', props.pkg.id) }
        : { label: __('Undo the handover', null, 'Store pickup'), icon: 'lucide-undo-2', theme: 'red', onClick: () => emit('undo-handover', props.pkg.id) },
    ],
  },
])

const itemOf = (line) =>
  props.itemsByDetail[line.so_detail] ?? { item_code: line.item_code, title: line.item_code, rate: line.rate, amount: line.amount, qty: line.qty }
</script>

<template>
  <section class="rounded-5 border border-outline-gray-2 bg-surface-base" :aria-labelledby="headingId">
    <header class="flex min-h-11 items-center gap-2 py-2 pe-2 ps-4">
      <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-2.5 gap-y-0.5">
        <h2 :id="headingId" class="flex shrink-0 items-center gap-2 text-base font-semibold text-ink-gray-9">
          <span class="lucide-store size-4" :class="isWaiting ? 'text-ink-green-6' : 'text-ink-gray-5'" aria-hidden="true" />
          {{ title }}
        </h2>
        <span class="min-w-0 text-sm tabular-nums text-ink-gray-5">{{ detail }}</span>
      </div>
      <Dropdown :options="menu" align="end">
        <Button
          variant="ghost"
          icon="lucide-ellipsis"
          :label="__('{0} actions', [title])"
          class="max-sm:relative max-sm:before:absolute max-sm:before:-inset-1"
        />
      </Dropdown>
    </header>

    <ul class="divide-y divide-outline-gray-1 border-t border-outline-gray-1">
      <FulfilmentItemRow
        v-for="(line, index) in pkg.lines"
        :key="line.dn_detail || line.so_detail || index"
        :currency="currency"
        :item="itemOf(line)"
        :qty="line.qty"
        :place-text="keptAt"
      />
    </ul>

    <footer
      v-if="isWaiting"
      class="flex flex-col gap-3 rounded-b-5 border-t border-outline-gray-1 px-4 py-3 sm:min-h-14 sm:flex-row sm:items-center sm:py-2"
    >
      <div class="min-w-0 flex-1 max-sm:order-last">
        <Button
          v-if="canResend"
          class="w-full max-sm:!text-base sm:-ms-2 sm:w-auto"
          variant="ghost"
          :size="buttonSize"
          icon-left="lucide-mail"
          :label="__('Send the email again', null, 'Store pickup')"
          :loading="busyAction === `resend:${pkg.id}`"
          :disabled="Boolean(busyAction && busyAction !== `resend:${pkg.id}`)"
          @click="emit('resend', pkg.id)"
        />
      </div>
      <Button
        class="w-full max-sm:!text-base sm:w-auto"
        variant="solid"
        theme="gray"
        :size="buttonSize"
        icon-left="lucide-hand-coins"
        :label="__('Hand over to the customer', null, 'Store pickup')"
        :disabled="Boolean(busyAction)"
        @click="emit('hand-over', pkg.id)"
      />
    </footer>
  </section>
</template>
