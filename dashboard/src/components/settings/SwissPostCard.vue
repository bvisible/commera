<!-- //// Neoffice — added file (no upstream equivalent).
     Swiss Post among the carriers (design board e4): its two accounts, its prices and the size of its labels, one line each. -->
<script setup>
import { computed } from 'vue'
import { Button, toast } from 'frappe-ui'
import { useSwissPost } from '../../data/swissPost'
import { errorMessage } from '../../data/errors'
import { shortDateTime } from '../../data/format'
import { __ } from '../../data/translation'

const emit = defineEmits(['edit'])
const { card, loading, change } = useSwissPost()

const accountText = (account, linked, missing) => {
  if (!account) return missing
  const checked = account.checked_at
    ? __('checked {0}', [shortDateTime(account.checked_at)], 'A postal account')
    : __('never checked', null, 'A postal account')
  return [linked, checked].join(' · ')
}

const rows = computed(() => {
  const { parcel, stamp, has_own_prices: hasOwnPrices, label_size: size } = card.value
  return [
    {
      part: 'parcel',
      title: __('Parcels', null, 'Swiss Post'),
      text: accountText(parcel, __('Franking licence {0}', [parcel?.number]), __('Not linked', null, 'A postal account')),
      isLinked: Boolean(parcel),
    },
    {
      part: 'stamp',
      title: __('WebStamp stamps'),
      text: accountText(stamp, __('Account {0}', [stamp?.number], 'WebStamp'), __('Not linked', null, 'A postal account')),
      isLinked: Boolean(stamp),
    },
    {
      part: 'prices',
      title: __('Price of the parcels'),
      text: hasOwnPrices
        ? __("Your own prices, and Swiss Post's public price for the others.")
        : __("Swiss Post's public price. With a contract, write your own."),
    },
    {
      part: 'size',
      title: __('Label size'),
      text: size === 'A5' ? __('{0}, on a sheet of paper', [size]) : __('{0}, on a label printer', [size]),
    },
  ]
})
const isLinked = computed(() => Boolean(card.value.parcel || card.value.stamp))

async function check(kind) {
  const { data, error } = await change('check_account', { kind })
  if (data) toast.success(__('Swiss Post accepts this account.'))
  else toast.error(errorMessage(error), { duration: 15000 })
}
</script>

<template>
  <section class="mb-3 rounded-6 border border-outline-gray-2" aria-label="La Poste">
    <div class="flex items-center gap-3 px-3 py-2.5">
      <!-- An icon holds the place of the logo: Swiss Post's own mark is not in our files. -->
      <div class="flex h-7 w-[4.5rem] shrink-0 items-center justify-center rounded-5 border border-outline-gray-2 bg-surface-base">
        <span class="lucide-mail size-4 text-ink-gray-7" aria-hidden="true" />
      </div>
      <div class="min-w-0 flex-1">
        <p class="m-0 text-base font-medium text-ink-gray-8">La Poste</p>
        <p class="m-0 mt-0.5 text-sm text-ink-gray-5">{{ __('Parcel labels and stamps, with the tracking number') }}</p>
      </div>
      <span v-if="isLinked" class="neo-pill neo-pill--success">{{ __('Linked', null, 'A carrier') }}</span>
    </div>
    <div class="divide-y divide-outline-gray-1 border-t border-outline-gray-1 px-3">
      <div v-for="row in rows" :key="row.part" class="flex flex-wrap items-center gap-3 py-2.5">
        <div class="min-w-40 flex-1">
          <p class="m-0 text-base text-ink-gray-8">{{ row.title }}</p>
          <p class="m-0 mt-1 text-sm text-ink-gray-5">{{ row.text }}</p>
        </div>
        <div class="flex shrink-0 items-center gap-2">
          <Button
            v-if="row.isLinked"
            variant="outline"
            :label="__('Check', null, 'A postal account')"
            :aria-label="__('Check the account: {0}', [row.title])"
            :disabled="loading"
            @click="check(row.part)"
          />
          <Button
            variant="outline"
            :label="row.isLinked === false ? __('Link', null, 'Link an account') : __('Edit')"
            :aria-label="`${row.isLinked === false ? __('Link', null, 'Link an account') : __('Edit')} · ${row.title}`"
            @click="emit('edit', row.part)"
          />
        </div>
      </div>
    </div>
  </section>
</template>
