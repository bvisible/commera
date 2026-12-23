<!-- //// Neoffice — added file (no upstream equivalent).
     « Change the price » of the ticked products, in two steps: the change, then every price before and after. Only the prices
     seen are written; another figure typed asks for a new preview. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { TabButtons, TextInput } from 'frappe-ui'
import NeoQuestion from './NeoQuestion.vue'
import { callBulk } from '../../data/bulkProducts'
import { errorMessage } from '../../data/errors'
import { fullPriceRange as priceRange, symbolFor } from '../../data/format'
import { productsText, tickedText } from '../product/bulkProducts'
import { __ } from '../../data/translation'

const props = defineProps({
  items: { type: Array, required: true },
  start: { type: Function, required: true },
})
const open = defineModel('open', { type: Boolean, required: true })

const mode = ref('raise')
const value = ref('')
const preview = ref(null)
const refusal = ref('')
const isWorking = ref(false)

watch(open, (isOpen) => {
  if (!isOpen) return
  mode.value = 'raise'
  value.value = ''
  preview.value = null
  refusal.value = ''
})
let asked = 0
watch([mode, value], () => {
  asked += 1
  preview.value = null
  refusal.value = ''
})
watch(mode, () => (value.value = ''))

const moving = computed(() => (preview.value?.products ?? []).filter((row) => row.changes))
const still = computed(() => (preview.value?.products ?? []).filter((row) => !row.changes))
const title = computed(() => (preview.value ? __('These prices change') : __('Change the price')))
const action = computed(() => {
  if (!preview.value) return __('See the prices')
  return moving.value.length === 1 ? __('Change 1 product') : __('Change {0} products', [moving.value.length])
})
const isReady = computed(() => (preview.value ? Boolean(preview.value.preview) : Number(value.value) > 0))
const range = (ends) => (ends ? priceRange(ends[0], ends[1]) : __('No price'))

async function submit() {
  isWorking.value = true
  refusal.value = ''
  const error = preview.value ? await write() : await look()
  isWorking.value = false
  if (error) refusal.value = errorMessage(error)
}

async function look() {
  const mine = asked
  const { data, error } = await callBulk('preview_prices', { item_codes: props.items, mode: mode.value, value: value.value })
  // The figure changed while the server was counting: this answer is for the one before.
  if (mine !== asked) return null
  preview.value = data
  return error
}

async function write() {
  const error = await props.start('price', [], { preview: preview.value.preview })
  if (error) preview.value = null
  else open.value = false
  return error
}
</script>

<template>
  <NeoQuestion
    v-model:open="open"
    :eyebrow="tickedText(props.items.length)"
    :title="title"
    :action="action"
    :loading="isWorking"
    :disabled="!isReady"
    @submit="submit"
  >
    <div class="flex flex-wrap items-end gap-3">
      <TabButtons
        v-model="mode"
        :options="[
          { label: __('Raise'), value: 'raise' },
          { label: __('Lower'), value: 'lower' },
          { label: __('Set a price'), value: 'set' },
        ]"
      />
      <TextInput
        v-model="value"
        class="w-32"
        type="number"
        inputmode="decimal"
        min="0"
        step="any"
        :disabled="isWorking"
        :aria-label="mode === 'set' ? __('Price') : __('Percentage')"
      >
        <template v-if="mode === 'set'" #prefix><span class="text-base text-ink-gray-6">{{ symbolFor() }}</span></template>
        <template v-else #suffix><span class="text-base text-ink-gray-6">%</span></template>
      </TextInput>
    </div>
    <p v-if="!preview" class="neo-line__meta mb-0 mt-3">
      {{ mode === 'set'
        ? __('Every variant takes this price, and a crossed-out price goes. You see the prices before anything changes.')
        : __('The price and the crossed-out price move together, rounded to the coins of your currency. You see the prices before anything changes.') }}
    </p>
    <template v-else>
      <div v-if="moving.length" class="neo-question__list mt-4">
        <div v-for="row in moving" :key="row.item" class="neo-price-row">
          <div class="min-w-0 flex-1">
            <p class="neo-line__name m-0 break-words">{{ row.title }}</p>
            <p v-if="row.crossed_after" class="neo-line__meta m-0 tabular-nums">
              {{ __('Crossed-out price: {0} instead of {1}', [range(row.crossed_after), range(row.crossed_before)]) }}
            </p>
            <p v-if="row.loses_discount" class="neo-line__meta m-0">{{ __('It is no longer on sale.') }}</p>
            <p v-if="row.unpriced" class="neo-line__meta m-0">
              {{ row.unpriced === 1 ? __('1 variant has no price and keeps none.') : __('{0} variants have no price and keep none.', [row.unpriced]) }}
            </p>
          </div>
          <p class="m-0 shrink-0 text-end tabular-nums">
            <span class="neo-line__meta">{{ range(row.before) }}</span>
            <span class="lucide-arrow-right mx-1.5 inline-block size-3.5 align-middle text-ink-gray-5 rtl:-scale-x-100" aria-hidden="true" />
            <span class="neo-line__name">{{ range(row.after) }}</span>
          </p>
        </div>
      </div>
      <p v-if="still.length" class="neo-line__meta mb-0 mt-3">{{ __('Same price as now: {0}.', [productsText(still.length)]) }}</p>
      <template v-if="preview.aside.length">
        <p class="neo-eyebrow mb-1 mt-5">{{ __('Stay as they are') }}</p>
        <div v-for="row in preview.aside" :key="row.item" class="neo-price-row">
          <span class="neo-line__name min-w-0 flex-1 break-words">{{ row.title }}</span>
          <span class="neo-line__meta shrink-0">{{ row.reason }}</span>
        </div>
      </template>
      <p class="neo-line__meta mb-0 mt-4">
        {{ __('Written in the price lists of the shop: {0}. The other price lists do not change.', [preview.price_lists.join(', ')]) }}
      </p>
    </template>
    <template #foot>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
    </template>
  </NeoQuestion>
</template>
