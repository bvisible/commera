<!-- //// Neoffice — added file (no upstream equivalent).
     One value for every ticked product: its category, its brand, its Google category, whether Google Shopping gets it, or
     taking it offline. One question, one answer. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Combobox, TabButtons } from 'frappe-ui'
import CategoryPicker from '../CategoryPicker.vue'
import NeoQuestion from './NeoQuestion.vue'
import { errorMessage } from '../../data/errors'
import { useLinkSearch } from '../../data/linkSearch'
import { tickedText } from '../product/bulkProducts'
import { __ } from '../../data/translation'

const props = defineProps({
  // unpublish, category, brand, google_category or google_shopping
  kind: { type: String, required: true },
  items: { type: Array, required: true },
  start: { type: Function, required: true },
})
const open = defineModel('open', { type: Boolean, required: true })

const WINDOWS = {
  unpublish: {
    title: __('Take these products offline?'),
    help: __('Shoppers no longer find them in any of your shops. Nothing is deleted, and you can publish them again.'),
    action: __('Unpublish'),
  },
  category: {
    title: __('Change the category'),
    help: __('It replaces the category of each product ticked. Their collections stay as they are.'),
    action: __('Change the category'),
  },
  brand: { title: __('Change the brand'), help: __('It replaces the brand of each product ticked.'), action: __('Change the brand') },
  google_category: {
    title: __('Choose the Google category'),
    help: __("Google's name or number for it. Left empty, each product takes the one of its category."),
    action: __('Save'),
  },
  google_shopping: {
    title: __('Send them to Google Shopping?'),
    help: __('Products that are not sent stay in your shops, and leave the Google feed.'),
    action: __('Save'),
  },
}
// What the pickers hold for "none": an empty value is "not chosen yet".
const NO_BRAND = '\u0000'
const NO_GOOGLE_CATEGORY = '\u0000'

const words = computed(() => WINDOWS[props.kind])
const category = ref('')
const brand = ref('')
const googleCategory = ref('')
const sending = ref('') // nothing chosen for the merchant: Enter at once must not take the products out of Google
const refusal = ref('')
const isSending = ref(false)

// "None" leaves the list once words are typed: first in it, Enter would take it and empty the products.
const withNone = (none, search, chosen, options) => {
  const typed = search.query.value?.trim()
  return typed && typed !== chosen ? options : [none, ...options]
}

const brands = useLinkSearch('bulk_products.get_brand_choices', () => ({}), () => (brand.value === NO_BRAND ? __('No brand') : brand.value))
const brandOptions = computed(() => {
  const names = new Set(brands.results.data ?? [])
  if (brand.value && brand.value !== NO_BRAND) names.add(brand.value)
  const none = { label: __('No brand'), value: NO_BRAND }
  return withNone(none, brands, brand.value === NO_BRAND ? none.label : brand.value, [...names].map((name) => ({ label: name, value: name })))
})
// Google's own list, more than five thousand, searched by its words on the server.
const googleCategoryLabel = ref('')
const googleCategories = useLinkSearch('bulk_products.get_google_category_choices', () => ({}), () => googleCategoryLabel.value)
const googleCategoryOptions = computed(() => {
  const found = new Map((googleCategories.results.data ?? []).map((option) => [option.value, option]))
  const chosen = googleCategory.value
  if (chosen && chosen !== NO_GOOGLE_CATEGORY && !found.has(chosen)) found.set(chosen, { value: chosen, label: googleCategoryLabel.value })
  return withNone({ label: __('No Google category'), value: NO_GOOGLE_CATEGORY }, googleCategories, googleCategoryLabel.value, [...found.values()])
})
function chooseGoogleCategory(value) {
  googleCategoryLabel.value = googleCategoryOptions.value.find((option) => option.value === value)?.label ?? ''
  googleCategory.value = value ?? ''
}

watch(open, (isOpen) => {
  if (!isOpen) return
  category.value = brand.value = googleCategory.value = googleCategoryLabel.value = refusal.value = ''
  sending.value = ''
})

const CHOSEN = { category, brand, google_category: googleCategory, google_shopping: sending }
const isReady = computed(() => !CHOSEN[props.kind] || Boolean(CHOSEN[props.kind].value))

function valuesOf() {
  if (props.kind === 'category') return { category: category.value }
  if (props.kind === 'brand') return { brand: brand.value === NO_BRAND ? '' : brand.value }
  if (props.kind === 'google_category') return { google_category: googleCategory.value === NO_GOOGLE_CATEGORY ? '' : googleCategory.value }
  if (props.kind === 'google_shopping') return { sent: sending.value === 'yes' ? 1 : 0 }
  return {}
}

async function submit() {
  isSending.value = true
  refusal.value = ''
  const error = await props.start(props.kind, props.items, valuesOf())
  isSending.value = false
  if (error) refusal.value = errorMessage(error)
  else open.value = false
}
</script>

<template>
  <NeoQuestion
    v-model:open="open"
    :eyebrow="tickedText(props.items.length)"
    :title="words.title"
    :action="words.action"
    :loading="isSending"
    :disabled="!isReady"
    @submit="submit"
  >
    <p class="m-0 text-p-base text-ink-gray-7">{{ words.help }}</p>
    <div v-if="props.kind !== 'unpublish'" class="mt-4">
      <CategoryPicker v-if="props.kind === 'category'" v-model="category" :aria-label="__('Category')" />
      <Combobox
        v-else-if="props.kind === 'brand'"
        v-model="brand"
        v-model:open="brands.open.value"
        v-model:query="brands.query.value"
        class="w-full"
        :options="brandOptions"
        :filterable="false"
        :loading="brands.results.loading"
        :label="__('Brand')"
        :placeholder="__('Search a brand')"
      />
      <Combobox
        v-else-if="props.kind === 'google_category'"
        v-model:open="googleCategories.open.value"
        v-model:query="googleCategories.query.value"
        class="w-full"
        :model-value="googleCategory"
        :options="googleCategoryOptions"
        :filterable="false"
        :loading="googleCategories.results.loading"
        :label="__('Google category')"
        :placeholder="__('Search a category of Google')"
        @update:model-value="chooseGoogleCategory"
      >
        <!-- Whole: two paths often differ by their last word only. -->
        <template #item-label="{ item }">
          <span class="block min-w-0 whitespace-normal break-words leading-snug">{{ item.label }}</span>
        </template>
      </Combobox>
      <TabButtons
        v-else
        v-model="sending"
        :options="[
          { label: __('Do not send'), value: 'no' },
          { label: __('Send'), value: 'yes' },
        ]"
      />
    </div>
    <template #foot>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
    </template>
  </NeoQuestion>
</template>
