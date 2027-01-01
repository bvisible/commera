<!-- //// Neoffice — added file (no upstream equivalent). The import of gift cards, step 3: every line, and how they were sold.
     Whether VAT was paid at the time is asked and never guessed: it decides what is booked when a card is used. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, DatePicker, Select, TabButtons } from 'frappe-ui'
import { bareMoney, count, fullMoney, longDate } from '../../../data/format'
import { DAY_FORMAT, downloadCorrections } from '../../../data/neoGiftCards'
import { __ } from '../../../data/translation'

const SHOWN = 200

const props = defineProps({ importer: { type: Object, required: true } })
const { flow, rows, wrong, isBegun } = props.importer

const tab = ref('all')
const tabs = computed(() => [
  { value: 'all', label: `${__('All', null, 'Lines of a file')} ${count(rows.value.length)}` },
  { value: 'wrong', label: `${__('To correct')} ${count(wrong.value.length)}` },
  { value: 'ready', label: `${__('Ready', null, 'Lines of a file')} ${count(flow.found.ready)}` },
])
// The lines to correct come first: they are what the merchant is here for.
const inTab = computed(() => {
  const ready = rows.value.filter((row) => !row.error)
  return { all: [...wrong.value, ...ready], wrong: wrong.value, ready }[tab.value]
})

const accounts = computed(() => flow.found.accounts.map((row) => ({ value: row.name, label: [row.account_number, row.account_name].filter(Boolean).join(' · ') })))
const soldHelp = computed(
  () => ({ with: __('The VAT was paid at the sale: the card is a discount when it is used.'), without: __('The VAT is counted when the card is used.') })[flow.sold] ?? __('Ask your accountant if you do not know: it cannot be changed afterwards.'),
)
const endOf = (row) => row.valid_upto || flow.defaultEnd
const noteOf = (row) => row.error || (row.expired ? __('Its date has passed: it comes in as expired.') : !row.valid_upto ? __('No date in the file.') : '')
</script>

<template>
  <div class="space-y-5">
    <div>
      <h2 class="text-lg-semibold text-ink-gray-9">{{ __('Check before importing') }}</h2>
      <p v-if="!isBegun" class="mt-1.5 text-p-base text-ink-gray-6">{{ __('No card is made yet, and no email leaves. The lines to correct are left out, in a file to download.') }}</p>
    </div>

    <p class="text-base tabular-nums text-ink-gray-8">
      <strong>{{ flow.found.ready === 1 ? __('1 card ready') : __('{0} cards ready', [count(flow.found.ready)]) }}</strong>
      <template v-if="wrong.length"> · {{ __('{0} to correct', [count(wrong.length)]) }}</template>
      · {{ __('{0} to honour', [fullMoney(flow.found.amount)]) }}
    </p>

    <div class="grid gap-4 sm:grid-cols-2">
      <label class="neo-help block">
        {{ __('Cards without a date, valid until') }}
        <DatePicker v-model="flow.defaultEnd" :format="DAY_FORMAT" :placeholder="__('No end', null, 'A gift card')" class="mt-1 w-full" :disabled="flow.isRunning || isBegun" />
      </label>
      <div>
        <label class="neo-help block">
          {{ __('These cards were sold') }} *
          <Select v-model="flow.sold" class="mt-1 w-full" :options="[{ value: 'without', label: __('Without VAT') }, { value: 'with', label: __('With VAT') }]" :placeholder="__('Choose')" :disabled="flow.isRunning || isBegun" />
        </label>
        <p class="neo-help mb-0 mt-1.5">{{ soldHelp }}</p>
      </div>
      <label v-if="flow.sold === 'without'" class="neo-help block sm:col-start-2">
        {{ __('Account that holds them') }} *
        <Select v-model="flow.account" class="mt-1 w-full" :options="accounts" :placeholder="__('Choose an account')" :disabled="flow.isRunning || isBegun" />
      </label>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3">
      <TabButtons v-model="tab" :options="tabs" />
      <Button v-if="wrong.length" variant="subtle" icon-left="lucide-download" :label="__('Download the lines to correct')" @click="downloadCorrections(wrong)" />
    </div>

    <div class="overflow-hidden rounded-5 border border-outline-gray-1" role="table" :aria-label="__('Lines of the file')">
      <div class="neo-cardlines neo-cardlines--head" role="row">
        <span role="columnheader">{{ __('Line', null, 'A line of a file') }}</span>
        <span role="columnheader">{{ __('Code') }}</span>
        <span role="columnheader" class="text-end">{{ __('Amount') }}</span>
        <span role="columnheader" class="text-end">{{ __('Valid until', null, 'Gift card') }}</span>
        <span role="columnheader">{{ __('State', null, 'A line of a file') }}</span>
      </div>
      <div v-for="row in inTab.slice(0, SHOWN)" :key="row.row" class="neo-cardlines" role="row">
        <span role="cell" class="text-ink-gray-6">{{ row.row }}</span>
        <span role="cell" class="min-w-0 break-all">{{ row.code || '—' }}</span>
        <span role="cell" class="text-end">{{ row.amount ? bareMoney(row.amount) : '—' }}</span>
        <span role="cell" class="text-end">{{ endOf(row) ? longDate(endOf(row)) : '—' }}</span>
        <span role="cell" class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <span class="neo-pill" :class="row.error ? 'neo-pill--danger' : 'neo-pill--success'">{{ row.error ? __('To correct') : __('Ready', null, 'A line of a file') }}</span>
          <span v-if="noteOf(row)" class="neo-line__meta">{{ noteOf(row) }}</span>
        </span>
      </div>
      <p v-if="!inTab.length" class="m-0 py-10 text-center text-p-sm text-ink-gray-6">{{ __('No rows here.') }}</p>
    </div>
    <p v-if="inTab.length > SHOWN" class="neo-help m-0">{{ __('The first {0} of {1} lines.', [SHOWN, count(inTab.length)]) }}</p>
  </div>
</template>
