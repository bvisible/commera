<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Analytics & pixels → Google Merchant (design board 28). Each control writes where the feed already reads:
     Commera Settings for the feed, the Item Group for its category. Nothing waits for a « Save ». -->
<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Select, SettingsBody, Skeleton, Switch, dialog, toast } from 'frappe-ui'
import EmptyState from '../EmptyState.vue'
import NeoDrawer from '../neo/NeoDrawer.vue'
import NeoGoogleCategorySelect from './NeoGoogleCategorySelect.vue'
import SettingsConfigHeader from './SettingsConfigHeader.vue'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count, shortDateTime } from '../../data/format'
import { loadMerchant, merchant, merchantApi, merchantError, reasonLabel, saveMerchant, useFeedCounts } from '../../data/googleMerchant'
import { __ } from '../../data/translation'
import { productRoute } from '../../ia/routes'
import { settings } from '../../ia/settings'
import { createWriteQueue } from '../../utils/sequence'

const emit = defineEmits(['back'])
const router = useRouter()

const TO_COMPLETE = 'to_complete'

loadMerchant()

const language = ref('')
const addresses = computed(() => merchant.value?.addresses ?? [])
const languageOptions = computed(() =>
  addresses.value.map((row) => ({ value: row.language, label: row.label || __("The shop's language") })),
)
const address = computed(() => addresses.value.find((row) => row.language === language.value)?.address ?? '')

const counts = useFeedCounts({ params: () => ({ language: language.value }), refetch: true })
const categories = useAdminRead('google_feed.get_google_categories', { quiet: true })
const groups = ref([])
watch(() => categories.data, (rows) => rows && (groups.value = rows), { immediate: true })

const busy = ref('')
// The switches share one request, so their writes wait their turn: a second one would abort the first.
const queueWrite = createWriteQueue()
async function run(key, write) {
  busy.value = key
  const saved = await queueWrite(write)
  if (busy.value === key) busy.value = ''
  if (!saved) return false
  toast.success(__('Saved'))
  counts.reload()
  return true
}

const saveSwitch = (field, value) => run(field, () => saveMerchant('save_google_merchant', { [field]: value ? 1 : 0 }))

const saveGroup = (row, values) =>
  run(row.group, async () => {
    const rows = await merchantApi.call('save_google_category', { group: row.group, ...values })
    if (rows) groups.value = rows
    return rows
  })

async function copy() {
  try {
    await navigator.clipboard.writeText(address.value)
    toast.success(__('Address copied'))
  } catch {
    toast.error(__('The address could not be copied. Select it and copy it by hand.'))
  }
}

function changeKey() {
  dialog.confirm({
    title: __('Change the key?'),
    message: __('The address Google has now stops answering at once. Give it the new one in Google Merchant Center.'),
    confirmLabel: __('Change the key'),
    onConfirm: async () => {
      if (await saveMerchant('change_feed_key')) toast.success(__('New address ready'))
    },
  })
}

const received = computed(() => {
  const data = counts.data
  if (!data) return ''
  const figures = __('{0} products sent, {1} left out.', [count(data.sent), count(data.left_out)])
  const last = merchant.value?.last_read
  return last ? `${__('Last read on {0}.', [shortDateTime(last)])} ${figures}` : `${__('Google has not come yet.')} ${figures}`
})

const missing = computed(() => {
  const found = counts.data?.missing ?? {}
  return [
    found.legal_pages?.length && __('Pages not translated yet: {0}.', [found.legal_pages.join(', ')]),
    found.shop_texts && __("The shop's own words are not translated in this language."),
  ].filter(Boolean)
})

const seeLabel = (number) => __('See the {0}', [count(number)])

// The products behind a figure, each one opening its page.
const isListOpen = ref(false)
const listed = ref({ title: '', rows: null, total: 0 })
async function openList(reason, title) {
  listed.value = { title, rows: null, total: 0 }
  isListOpen.value = true
  const data = await merchantApi.call('get_feed_products', { reason, language: language.value })
  if (!data) return (isListOpen.value = false)
  listed.value = { title, rows: data.products, total: data.count }
}
function openProduct(row) {
  isListOpen.value = false
  settings.open = false
  router.push(productRoute(row.product, row.name))
}
</script>

<template>
  <SettingsConfigHeader
    title="Google Merchant"
    :description="__('Your products in Google Shopping. Google comes to read them at an address you give it.')"
    @back="emit('back')"
  />

  <SettingsBody v-scroll-fade>
    <EmptyState v-if="merchantError && !merchant" compact icon="lucide-triangle-alert" :title="__('The Google settings could not be read')" :description="errorMessage(merchantError)">
      <Button :label="__('Try again')" @click="loadMerchant" />
    </EmptyState>
    <div v-else-if="!merchant" class="flex flex-col gap-4 pt-4" aria-hidden="true">
      <Skeleton class="h-16 w-full rounded-xl" />
      <Skeleton class="h-72 w-full rounded-xl" />
    </div>

    <div v-else class="neo-set">
      <p v-if="merchant.prices_hidden" class="neo-note mt-3">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __('Your shop hides its prices from visitors: Google gets nothing while it does.') }}</span>
      </p>

      <label class="neo-set__row">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('Give the products to Google') }}</span>
          <span class="neo-line__meta">{{ merchant.on ? __('On: Google reads them at the address below.') : __('Off: the address below no longer answers.') }}</span>
        </span>
        <Switch size="sm" :aria-label="__('Give the products to Google')" :model-value="merchant.on" :disabled="busy === 'on'" @update:model-value="saveSwitch('on', $event)" />
      </label>

      <section class="neo-set__row neo-set__row--stack">
        <div class="flex w-full flex-wrap items-center gap-3">
          <span class="neo-set__text">
            <span class="neo-line__name">{{ __('The address to give Google') }}</span>
            <span class="neo-line__meta">
              {{ merchant.has_key ? __('To paste in Google Merchant Center. It holds a key: do not publish it.') : __('To paste in Google Merchant Center.') }}
            </span>
          </span>
          <Select v-if="languageOptions.length > 1" v-model="language" class="w-56" :options="languageOptions" :aria-label="__('Language')" />
        </div>
        <div class="flex w-full flex-wrap items-center gap-2">
          <code class="neo-address basis-64">{{ address }}</code>
          <Button variant="outline" size="md" icon-left="lucide-copy" :label="__('Copy')" @click="copy" />
          <Button variant="ghost" size="md" :label="merchant.has_key ? __('Change the key') : __('Add a key')" @click="changeKey" />
        </div>
      </section>

      <label class="neo-set__row">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('Second-hand products too') }}</span>
          <span class="neo-line__meta">{{ __('With their condition, as Google asks.') }}</span>
        </span>
        <Switch size="sm" :aria-label="__('Second-hand products too')" :model-value="merchant.second_hand" :disabled="busy === 'second_hand'" @update:model-value="saveSwitch('second_hand', $event)" />
      </label>

      <label class="neo-set__row">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('The weight') }}</span>
          <span class="neo-line__meta">{{ __("Each product's own, so that Google works out the delivery.") }}</span>
        </span>
        <Switch size="sm" :aria-label="__('The weight')" :model-value="merchant.weight" :disabled="busy === 'weight'" @update:model-value="saveSwitch('weight', $event)" />
      </label>

      <section class="py-5">
        <h3 class="neo-card__title">{{ __('What Google got') }}</h3>
        <p v-if="counts.error" class="neo-error" role="alert">{{ errorMessage(counts.error) }}</p>
        <Skeleton v-else-if="!counts.data" class="mt-3 h-24 w-full rounded-xl" />
        <template v-else>
          <p class="neo-help m-0">{{ received }}</p>
          <p v-for="text in missing" :key="text" class="neo-help m-0 mt-1">{{ text }}</p>

          <div v-if="counts.data.reasons.length" class="neo-card mt-4">
            <h4 class="neo-line__name m-0 mb-2">{{ __('Why they are left out') }}</h4>
            <div v-for="row in counts.data.reasons" :key="row.reason" class="neo-row">
              <span class="neo-reason__count">{{ count(row.count) }}</span>
              <span class="min-w-0 flex-1">{{ reasonLabel(row.reason) }}</span>
              <button type="button" class="neo-textlink" @click="openList(row.reason, reasonLabel(row.reason))">{{ seeLabel(row.count) }}</button>
            </div>
          </div>

          <div v-if="counts.data.to_complete" class="neo-card mt-4">
            <h4 class="neo-line__name m-0 mb-2">{{ __('Sent, but to complete') }}</h4>
            <div class="neo-row">
              <span class="neo-reason__count">{{ count(counts.data.to_complete) }}</span>
              <span class="min-w-0 flex-1">{{ __('Without a barcode or a brand') }}</span>
              <button type="button" class="neo-textlink" @click="openList(TO_COMPLETE, __('Without a barcode or a brand'))">{{ seeLabel(counts.data.to_complete) }}</button>
            </div>
          </div>
        </template>
      </section>

      <section class="pb-6">
        <h3 class="neo-card__title">{{ __("Your categories at Google's") }}</h3>
        <p class="neo-help m-0">{{ __('Each product takes the one of its category. An exception is set on its page.') }}</p>
        <p v-if="categories.error" class="neo-error" role="alert">{{ errorMessage(categories.error) }}</p>
        <Skeleton v-else-if="!categories.data" class="mt-3 h-40 w-full rounded-xl" />
        <div v-for="row in groups" :key="row.group" class="neo-set__row flex-wrap">
          <span class="neo-line__name min-w-0 flex-1 basis-36">{{ row.label }}</span>
          <NeoGoogleCategorySelect
            class="w-full sm:w-72"
            :model-value="row.category"
            :current-label="row.category_label"
            :inherited="row.category ? '' : row.inherited_label"
            :label="__('Category of {0} at Google', [row.label])"
            :disabled="busy === row.group || !row.sent"
            @update:model-value="saveGroup(row, { category: $event })"
          />
          <label class="flex w-32 items-center justify-end gap-3">
            <span class="neo-line__meta">{{ row.sent ? __('Sent', null, 'Products given to Google') : __('Left out', null, 'Products given to Google') }}</span>
            <Switch
              size="sm"
              :aria-label="__('Send the products of {0}', [row.label])"
              :model-value="row.sent"
              :disabled="busy === row.group || row.left_out_above"
              @update:model-value="saveGroup(row, { sent: $event ? 1 : 0 })"
            />
          </label>
        </div>
        <div class="neo-set__row">
          <span class="neo-line__name flex-1">{{ __('Gift cards') }}</span>
          <span class="neo-line__meta">{{ __('Never at Google') }}</span>
        </div>
      </section>
    </div>
  </SettingsBody>

  <NeoDrawer v-model:open="isListOpen" small eyebrow="Google Merchant" :title="listed.title">
    <Skeleton v-if="!listed.rows" class="h-40 w-full rounded-xl" />
    <template v-else>
      <button v-for="row in listed.rows" :key="row.name" type="button" class="neo-set__row neo-set__row--link w-full text-start" @click="openProduct(row)">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ row.display_name || row.product }}</span>
          <span v-if="row.option" class="neo-line__meta">{{ row.option }}</span>
        </span>
        <span class="lucide-chevron-right size-4 shrink-0 text-ink-gray-6 rtl:rotate-180" aria-hidden="true" />
      </button>
      <p v-if="listed.total > listed.rows.length" class="neo-help">{{ __('The first {0} of {1}.', [count(listed.rows.length), count(listed.total)]) }}</p>
    </template>
    <template #rail>
      <p class="neo-help m-0 pe-8">{{ __('Open a product to complete it: Google reads the change at its next visit.') }}</p>
    </template>
  </NeoDrawer>
</template>
