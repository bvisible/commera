<script setup>
import { computed } from 'vue'
import { Badge, Button } from 'frappe-ui'
import { chargeLabel } from '../../data/deliveryOptions'
//// Neoffice — the edge of a delivery band reads to the centime: 49.90 reads CHF49.90, never CHF50.
//// Upstream's `money` rounds to whole units. To remove when upstream's `money` keeps the cents of an amount that has some.
import { exactMoney as money } from '../../data/format'
import { beforeTaxLabel } from '../../data/deliverySums' //// Neoffice
import { __ } from '../../data/translation'

const props = defineProps({
  rows: { type: Array, default: () => [] },
  options: { type: Array, default: () => [] },
  readOnly: { type: Boolean, default: false }, //// Neoffice
  pricesIncludeTax: { type: Boolean, default: false }, //// Neoffice
})

defineEmits(['edit'])

const optionByName = computed(() => Object.fromEntries(props.options.map((option) => [option.name, option])))

const tableRows = computed(() =>
  props.rows.map((row) => {
    const option = optionByName.value[row.shipping_service]
    return {
      ...row,
      title: option?.title ?? row.shipping_service,
      provider: option?.provider ?? '',
      charge: chargeLabel(row),
    }
  }),
)
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)_auto_auto_auto] items-center gap-x-4" role="table">
    <div class="col-span-full grid grid-cols-subgrid pb-2" role="row">
      <span class="text-p-sm text-ink-gray-5" role="columnheader">{{ __('Service') }}</span>
      <!-- //// Neoffice — the total a buyer reads, and under it what the ERP's rule keeps, before tax -->
      <span class="text-end text-p-sm text-ink-gray-5" role="columnheader">{{
        pricesIncludeTax ? __('Order total from, tax included') : __('Order total from')
      }}</span>
      <span class="text-end text-p-sm text-ink-gray-5" role="columnheader">{{ __('Charge') }}</span>
      <span role="columnheader"><span class="sr-only">{{ __('Edit') }}</span></span>
    </div>

    <div
      v-for="row in tableRows"
      :key="row.name"
      class="col-span-full grid grid-cols-subgrid items-center border-t border-outline-gray-1 py-1.5"
      role="row"
    >
      <div class="flex min-w-0 items-center gap-2" role="cell">
        <span class="truncate text-base text-ink-gray-8">{{ row.title }}</span>
        <Badge v-if="row.provider" :label="row.provider" theme="gray" variant="subtle" size="sm" />
      </div>
      <!-- //// Neoffice — the sum a buyer reads, and the rule's own before tax -->
      <span class="text-end text-base tabular-nums text-ink-gray-7" role="cell">
        {{ money(row.shown_from) }}
        <span v-if="beforeTaxLabel(row.from_value, pricesIncludeTax)" class="block text-p-sm text-ink-gray-5">{{
          beforeTaxLabel(row.from_value, pricesIncludeTax)
        }}</span>
      </span>
      <span class="text-end text-base tabular-nums text-ink-gray-8" role="cell">{{ row.charge }}</span>
      <div role="cell">
        <!-- //// Neoffice — no edit for who only reads -->
        <Button v-if="!readOnly" :label="__('Edit')" variant="ghost" @click="$emit('edit', row)" />
      </div>
    </div>
  </div>
</template>
