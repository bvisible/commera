<!-- //// Neoffice — added file (no upstream equivalent): price shown or on request, empty shelf, condition (design board 23).
     Each choice holds for every size; sizes that differ show none. -->
<script setup>
import { computed } from 'vue'
import { FormControl, TabButtons } from 'frappe-ui'
import { MAX_DELAY, isDelay } from '../../data/productSheet'
import { __ } from '../../data/translation'

const props = defineProps({
  draft: { type: Object, required: true },
  sheet: { type: Object, required: true },
})

// The buttons hold words, the draft yes, no or nothing.
const asWord = (field, yes, no) =>
  computed({
    get: () => (props.draft[field] == null ? undefined : props.draft[field] ? yes : no),
    set: (word) => (props.draft[field] = word === yes),
  })
const price = asWord('price_on_request', 'request', 'shown')
const emptyShelf = asWord('backorder', 'order', 'stop')
const condition = computed({
  get: () => props.draft.condition ?? undefined,
  set: (value) => (props.draft.condition = value),
})

const varies = (field) => props.sheet.varies?.includes(field) && props.draft[field] == null
const sellsWithoutStock = computed(() => props.sheet.sells_out_of_stock || props.draft.backorder)
const delayError = computed(() => (isDelay(props.draft.lead_time_days) ? '' : __('Enter a number of days between 0 and {0}.', [MAX_DELAY])))
const promise = computed(() => {
  const days = Number(props.draft.lead_time_days) || 0
  if (!days) return __('On order')
  return days === 1 ? __('On order, ships within 1 day') : __('On order, ships within {0} days', [days])
})
</script>

<template>
  <div>
    <div class="neo-row flex-wrap">
      <div class="min-w-0 flex-1 basis-56">
        <p class="neo-line__name m-0">{{ __('The price on the page') }}</p>
        <p class="neo-help m-0">{{ varies('price_on_request') ? __('Not the same for every size. Choose here to set them all.') : __('On request: no price and no cart, a button to write to you.') }}</p>
      </div>
      <TabButtons
        v-model="price"
        :aria-label="__('The price on the page')"
        :options="[
          { label: __('Shown', null, 'The price of a product'), value: 'shown' },
          { label: __('On request', null, 'The price of a product'), value: 'request' },
        ]"
      />
    </div>

    <div v-if="sheet.keeps_stock" class="neo-row flex-wrap">
      <div class="min-w-0 flex-1 basis-56">
        <p class="neo-line__name m-0">{{ __('When the stock is at zero') }}</p>
        <p v-if="sheet.sells_out_of_stock" class="neo-help m-0">{{ __('Your shop sells every product without stock: this is set for the whole shop.') }}</p>
        <p v-else-if="varies('backorder')" class="neo-help m-0">{{ __('Not the same for every size. Choose here to set them all.') }}</p>
      </div>
      <TabButtons
        v-if="!sheet.sells_out_of_stock"
        v-model="emptyShelf"
        :aria-label="__('When the stock is at zero')"
        :options="[
          { label: __('Stop selling'), value: 'stop' },
          { label: __('Sell on order'), value: 'order' },
        ]"
      />
      <div v-if="sellsWithoutStock" class="flex w-full flex-wrap items-center gap-x-4 gap-y-2">
        <div class="flex items-center gap-3">
          <label class="neo-label" for="product-lead-time">{{ __('Announced delay') }}</label>
          <FormControl
            id="product-lead-time"
            v-model="draft.lead_time_days"
            class="w-28"
            type="number"
            inputmode="numeric"
            min="0"
            :max="MAX_DELAY"
            :aria-invalid="Boolean(delayError)"
            :placeholder="varies('lead_time_days') ? __('Varies') : '0'"
          >
            <template #suffix><span class="text-sm text-ink-gray-6">{{ __('days') }}</span></template>
          </FormControl>
        </div>
        <p v-if="delayError" class="neo-error m-0" role="alert">{{ delayError }}</p>
        <p v-else class="m-0 flex items-center gap-2 text-sm text-ink-gray-8">
          <span class="size-2 shrink-0 rounded-full bg-[var(--neo-accent-text)]" aria-hidden="true" />{{ `« ${promise} »` }}
        </p>
      </div>
    </div>

    <div class="neo-row flex-wrap">
      <div class="min-w-0 flex-1 basis-56">
        <p class="neo-line__name m-0">{{ __('This product is') }}</p>
        <p v-if="varies('condition')" class="neo-help m-0">{{ __('Not the same for every size. Choose here to set them all.') }}</p>
      </div>
      <TabButtons
        v-model="condition"
        :aria-label="__('This product is')"
        :options="[
          { label: __('New', null, 'The condition of a product'), value: 'New' },
          { label: __('Refurbished'), value: 'Refurbished' },
          { label: __('Second-hand'), value: 'Second-hand' },
        ]"
      />
    </div>
  </div>
</template>
