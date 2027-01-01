<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Gift cards: what the card looks like. What it is sold for is on its product, as for any product. The card is
     drawn by the server (commera_loyalty/card_art.py), so what shows here is what the buyer gets. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Popover, Select, Skeleton, Switch, toast, useFileUpload } from 'frappe-ui'
import ColorPicker from '../ColorPicker.vue'
import EmptyState from '../EmptyState.vue'
import SwatchDot from '../SwatchDot.vue'
import GiftCardDrawing from '../giftcards/GiftCardDrawing.vue'
import NeoSettingsPane from '../neo/NeoSettingsPane.vue'
import { useAdminRead } from '../../data/api'
import { pendingCustomerEmail } from '../../data/customerEmails'
import { errorMessage } from '../../data/errors'
import { moneyIn } from '../../data/format'
import { CARD_MODELS, cardsApi, useCardPreview } from '../../data/neoGiftCards'
import { loadShopsOnce, shopsPage } from '../../data/shops'
import { __ } from '../../data/translation'
import { productRoute } from '../../ia/routes'
import { settings } from '../../ia/settings'
import { createWriteQueue } from '../../utils/sequence'

const PHOTO = 'Photo'
const TO_TRY = [25, 50, 100, 150]

const props = defineProps({ active: { type: Boolean, default: false } })

const router = useRouter()
const request = useAdminRead('gift_cards.get_gift_card_settings', { quiet: true })
const page = ref(null)
watch(() => request.data, (data) => data && (page.value = data), { immediate: true })
// The window keeps its parts: the amounts are changed on the product, so they are read again on the way back.
watch(() => props.active, (isActive) => isActive && page.value && request.reload())

loadShopsOnce()
const shop = ref('')
const shops = computed(() => (shopsPage.value?.shops ?? []).map((row) => ({ value: row.name, label: row.title })))
watch(shops, (rows) => rows.length && !shop.value && (shop.value = rows[0].value), { immediate: true })

const amounts = computed(() => (page.value?.amounts.length ? page.value.amounts.slice(0, 6) : TO_TRY))
const amount = ref(null)
watch(amounts, (rows) => rows.includes(amount.value) || (amount.value = rows[Math.min(1, rows.length - 1)]), { immediate: true })

const look = computed(() => ({ shop: shop.value || undefined, colour: colour.value }))
const preview = useCardPreview(computed(() => page.value && { ...look.value, amount: amount.value, model: page.value.model, photo: page.value.photo || undefined }))

// The colour is the shop's own while the merchant has chosen none.
const ownColour = ref(false)
const colour = ref('')
watch(page, (saved) => {
  colour.value = saved.colour ?? ''
  ownColour.value = Boolean(saved.colour)
})
const busy = ref('')
// The model and the colour share one request, so their writes wait their turn: a second one would abort the first.
const queueWrite = createWriteQueue()
async function save(key, values) {
  busy.value = key
  const { data } = await queueWrite(() => cardsApi.attempt('save_gift_card_settings', { values: JSON.stringify(values) }))
  if (busy.value === key) busy.value = ''
  if (!data) return false
  page.value = data
  toast.success(__('Saved'))
  return true
}
function followShop(follows) {
  if (follows) return page.value.colour ? save('colour', { colour: null }) : ((ownColour.value = false), (colour.value = ''))
  colour.value = preview.value?.colour ?? ''
  ownColour.value = true
}
const saveColour = () => colour.value !== (page.value.colour ?? '') && save('colour', { colour: colour.value })

// Each model, small, with the shop and the colour chosen above.
const drawings = ref({})
watch(
  () => page.value && { ...look.value, photo: page.value.photo || undefined },
  async (asked, before) => {
    if (!asked || JSON.stringify(asked) === JSON.stringify(before)) return
    const { data } = await cardsApi.attempt('draw_gift_card_models', asked, { quiet: true })
    if (data) drawings.value = data
  },
)

const { upload } = useFileUpload()
const photoInput = ref(null)
function choose(model) {
  if (model === PHOTO && !page.value.photo) return photoInput.value.click()
  if (model !== page.value.model) save('model', { model })
}
async function sendPhoto(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  busy.value = 'model'
  try {
    const { file_url: photo } = await upload(file, { private: false })
    await save('model', { model: PHOTO, photo })
  } catch (error) {
    toast.error(errorMessage(error))
  } finally {
    busy.value = ''
  }
}

async function sellCards() {
  busy.value = 'start'
  const { data } = await cardsApi.attempt('start_gift_card')
  busy.value = ''
  if (data) router.push(productRoute(data.item))
}

function openEmail() {
  pendingCustomerEmail.value = 'gift_card'
  settings.tab = 'emails'
}
</script>

<template>
  <NeoSettingsPane :title="__('Gift cards')" :sentence="__('The card draws itself, with your logo and your colour.')">
    <EmptyState v-if="request.error && !page" compact icon="lucide-triangle-alert" :title="__('The gift card settings could not be read')" :description="errorMessage(request.error)">
      <Button :label="__('Try again')" @click="request.reload()" />
    </EmptyState>
    <div v-else-if="!page" class="flex flex-col gap-4" aria-hidden="true">
      <Skeleton class="h-72 w-full rounded-xl" />
      <Skeleton class="h-40 w-full rounded-xl" />
    </div>

    <div v-else class="neo-set">
      <div class="neo-showcase">
        <Skeleton v-if="!preview" class="aspect-[640/400] w-full rounded-xl" />
        <GiftCardDrawing v-else :drawing="preview.drawing" />
        <div class="flex min-w-0 flex-col gap-4">
          <div>
            <p id="try-amount" class="neo-label mb-2 mt-0">{{ __('Try an amount') }}</p>
            <div class="neo-amounts" role="group" aria-labelledby="try-amount">
              <button v-for="value in amounts" :key="value" type="button" class="neo-amount" :aria-pressed="value === amount" @click="amount = value">
                {{ moneyIn(value, page.currency) }}
              </button>
            </div>
          </div>
          <label v-if="shops.length > 1" class="block">
            <span class="neo-label mb-1 block">{{ __('In the shop') }}</span>
            <Select v-model="shop" variant="outline" class="w-full" :options="shops" />
          </label>
        </div>
        <p v-if="preview" class="neo-help m-0" aria-live="polite">{{ preview.why }}</p>
      </div>

      <section class="neo-set__row neo-set__row--stack">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('The model', null, 'Drawing of a gift card') }}</span>
          <span class="neo-line__meta">{{ __('The larger the amount, the more the drawing opens.') }}</span>
        </span>
        <div class="neo-models" role="group" :aria-label="__('The model', null, 'Drawing of a gift card')">
          <button v-for="model in page.models" :key="model" type="button" class="neo-model" :aria-pressed="model === page.model" :disabled="busy === 'model'" @click="choose(model)">
            <GiftCardDrawing v-if="drawings[model]" :drawing="drawings[model]" />
            <span v-else class="neo-model__empty"><span class="lucide-image-plus size-5" aria-hidden="true" /></span>
            <span class="neo-model__name">
              <span class="min-w-0 truncate">{{ CARD_MODELS[model] }}</span>
              <span v-if="model === page.model" class="neo-model__tick"><span class="lucide-check size-3" aria-hidden="true" /></span>
            </span>
          </button>
        </div>
        <button v-if="page.photo && page.model === PHOTO" type="button" class="neo-textlink self-start" @click="photoInput.click()">{{ __('Change the photo') }}</button>
        <input ref="photoInput" type="file" accept="image/jpeg,image/png" class="hidden" @change="sendPhoto" />
      </section>

      <div class="neo-set__row">
        <label for="card-follows" class="neo-set__text">
          <span class="neo-line__name">{{ __('Follow the shop') }}</span>
          <span class="neo-line__meta">{{ __('The logo and the colour of its theme. Off: you choose a colour.') }}</span>
        </label>
        <Popover v-if="ownColour" align="end" :offset="4" :auto-focus="false" @close="saveColour">
          <template #trigger="{ open }">
            <button type="button" class="neo-boxfield" :aria-label="__('Colour of the card')" :aria-expanded="open">
              <SwatchDot :color="colour" :label="__('Colour of the card')" size="md" />
              <span class="uppercase tabular-nums">{{ colour }}</span>
              <span class="lucide-chevron-down size-3.5 text-ink-gray-6" aria-hidden="true" />
            </button>
          </template>
          <template #default>
            <div class="w-56 p-3"><ColorPicker v-model="colour" /></div>
          </template>
        </Popover>
        <Switch id="card-follows" size="sm" :aria-label="__('Follow the shop')" :model-value="!ownColour" :disabled="busy === 'colour'" @update:model-value="followShop" />
      </div>

      <div class="neo-set__row">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('The amounts, the duration, the shops') }}</span>
          <span class="neo-line__meta">{{ page.item ? __('They are set on the product « Gift card ».') : __('Your shop sells no gift card yet. It is a product, which you publish when it is ready.') }}</span>
        </span>
        <Button v-if="page.item" variant="subtle" size="md" icon-right="lucide-arrow-right rtl:-scale-x-100" :label="__('Open', null, 'Button')" @click="router.push(productRoute(page.item))" />
        <Button v-else variant="solid" theme="gray" size="md" :label="__('Sell a gift card')" :loading="busy === 'start'" @click="sellCards" />
      </div>

      <div class="neo-set__row">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('The email « Your gift card »') }}</span>
          <span class="neo-line__meta">{{ page.own_email ? __('Your shop sends its own: {0}.', [page.own_email]) : __('The same card, with its code and its date.') }}</span>
        </span>
        <Button v-if="!page.own_email" variant="subtle" size="md" icon-right="lucide-arrow-right rtl:-scale-x-100" :label="__('See')" @click="openEmail" />
      </div>
    </div>
  </NeoSettingsPane>
</template>
