<!-- //// Neoffice — added file (no upstream equivalent).
     What Google Shopping takes of the product, and what the page still lacks (design board 24). -->
<script setup>
import { computed, nextTick, ref } from 'vue'
import { Button, FormControl, Switch } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import ProductSection from './ProductSection.vue'
import { stockRows } from './productDetail'
import { pointsSentence, productPoints } from '../../data/productPoints'
import { isBarcode } from '../../data/productSheet'
import { __ } from '../../data/translation'

const props = defineProps({
  draft: { type: Object, required: true },
  product: { type: Object, required: true },
})
const emit = defineEmits(['open-tab'])

const feed = computed(() => props.product.google.feed ?? {})
const isLeftOut = computed(() => Boolean(feed.value.leaves_category_out || feed.value.leaves_used_out))
const varies = (field) => props.product.sheet.varies?.includes(field) && props.draft[field] == null
const isSent = computed({
  get: () => !isLeftOut.value && props.draft.kept_out_of_google === false,
  set: (value) => (props.draft.kept_out_of_google = !value),
})
const hint = computed(() => {
  if (!feed.value.is_on) return __('Your shop sends nothing to Google Shopping yet. What you set here waits for the day it does.')
  if (feed.value.leaves_category_out) return __('The category {0} is kept out of Google Shopping, and this product with it.', [props.product.category])
  if (feed.value.leaves_used_out) return __('Your shop sends no used unit to Google Shopping.')
  if (varies('kept_out_of_google')) return __('Some variants are sent, others not. Switch it on to send them all.')
  return __('Sent to Google. Off: this product stays out.')
})

const hasCategory = computed(() => props.draft.google_category != null || varies('google_category'))
const categoryHint = computed(() =>
  feed.value.category
    ? __('The one of the category {0}, unless you change it here.', [props.product.category])
    : __("Google's name or number for this kind of product."),
)

const rows = computed(() => props.draft.barcodes)
const names = computed(() => new Map(stockRows(props.product).map((row) => [row.id, row.title])))
const filled = computed(() => rows.value.filter((row) => row.barcode).length)
const problem = (row) => (row.barcode && !isBarcode(row.barcode) ? __('8, 12, 13 or 14 digits, the last one checks the others.') : '')
const hasProblem = computed(() => rows.value.some(problem))
const isTyping = ref(false)

const lacks = computed(() => productPoints(props.product))
async function fill(point) {
  if (point.tab) return emit('open-tab', point.tab)
  if (point.field === 'barcode' && rows.value.length > 1) return (isTyping.value = true)
  await nextTick()
  document.getElementById(`product-${point.field}`)?.focus()
}
</script>

<template>
  <ProductSection id="product-google-shopping" title="Google Shopping" :hint="hint">
    <template #actions>
      <Switch v-model="isSent" :disabled="isLeftOut" aria-label="Google Shopping" />
    </template>
    <div v-if="rows.length" class="grid gap-4 sm:grid-cols-2">
      <div v-if="hasCategory">
        <FormControl
          id="product-category"
          v-model="draft.google_category"
          list="google-categories"
          :label="__('Google category')"
          :description="categoryHint"
          :placeholder="varies('google_category') ? __('Varies') : feed.category"
        />
        <datalist id="google-categories">
          <option v-for="category in feed.known_categories" :key="category" :value="category" />
        </datalist>
      </div>
      <FormControl
        v-if="rows.length === 1"
        id="product-barcode"
        v-model.trim="rows[0].barcode"
        :label="__('Barcode (EAN)')"
        :placeholder="__('13 digits')"
        inputmode="numeric"
        :error="problem(rows[0])"
      />
      <div v-else>
        <p class="m-0 mb-1.5 text-sm text-ink-gray-6">{{ __('Barcodes (EAN)') }}</p>
        <div class="flex min-h-8 items-center gap-3">
          <span class="neo-line__name" :class="{ 'text-ink-red-7': hasProblem }">{{ __('{0} of {1}', [filled, rows.length]) }}</span>
          <button type="button" class="neo-textlink" @click="isTyping = true">{{ __('Enter them') }}</button>
        </div>
      </div>
    </div>

    <div :class="{ 'mt-5 border-t border-outline-gray-1 pt-4': rows.length }">
      <p class="neo-help m-0">{{ pointsSentence(lacks) }}</p>
      <ul v-if="lacks.points.length" class="m-0 mt-1 list-none p-0">
        <li v-for="point in lacks.points" :key="point.id" class="neo-row first:border-t-0">
          <span class="lucide-circle-alert size-4 shrink-0 text-ink-amber-6" aria-hidden="true" />
          <span class="neo-line__name min-w-0 flex-1">{{ point.label }}</span>
          <button type="button" class="neo-textlink shrink-0" :aria-label="`${point.label} : ${point.action}`" @click="fill(point)">{{ point.action }}</button>
        </li>
      </ul>
    </div>

    <NeoDrawer v-model:open="isTyping" small :eyebrow="product.title" :title="__('Barcodes (EAN)')">
      <ul class="m-0 list-none space-y-3 p-0">
        <li v-for="row in rows" :key="row.item_code">
          <FormControl
            v-model.trim="row.barcode"
            :label="names.get(row.item_code) ?? row.item_code"
            :placeholder="__('13 digits')"
            inputmode="numeric"
            :error="problem(row)"
          />
        </li>
      </ul>
      <template #foot>
        <p class="neo-help m-0 flex-1">{{ __('Saved with the page.') }}</p>
        <Button variant="solid" theme="gray" :label="__('Done')" @click="isTyping = false" />
      </template>
    </NeoDrawer>
  </ProductSection>
</template>
