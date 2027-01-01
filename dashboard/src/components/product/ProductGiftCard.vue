<!-- //// Neoffice — added file (no upstream equivalent).
     What a gift card has in place of a price, photos and a stock (design board 10b): its amounts, its drawing, its email.
     The amounts are part of the page's draft: the page's Save writes them, its Discard puts them back. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { Button, Skeleton, Switch, TextInput } from 'frappe-ui'
import GiftCardDrawing from '../giftcards/GiftCardDrawing.vue'
import EmptyState from '../EmptyState.vue'
import ProductSection from './ProductSection.vue'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { pendingCustomerEmail } from '../../data/customerEmails'
import { bareMoney, count, fullMoney, symbolFor } from '../../data/format'
import { CARD_MODELS, asTyped, cardsApi, moneyAsTyped, toNumber, useCardPreview } from '../../data/neoGiftCards'
import { __ } from '../../data/translation'
import { openSettings } from '../../ia/settingsRoute'

const AMOUNTS_AT_MOST = 12

// The tab open on the page: « details » shows the three parts, the others one each.
const props = defineProps({ tab: { type: String, required: true }, saving: { type: Boolean, default: false } })
const shows = (part) => props.tab === 'details' || props.tab === part

const request = useAdminRead('gift_cards.get_gift_card_settings', { quiet: true })
const page = ref(null)
const form = reactive({ amounts: [], allow_custom: false, min: '', max: '', valid_months: '' })
const typed = (saved) => ({
  amounts: [...saved.amounts],
  allow_custom: saved.allow_custom,
  min: moneyAsTyped(saved.min),
  max: moneyAsTyped(saved.max),
  valid_months: saved.valid_months ? asTyped(saved.valid_months) : '',
})
function show(saved) {
  page.value = saved
  Object.assign(form, typed(saved))
}
watch(() => request.data, (saved) => saved && show(saved), { immediate: true })
const isDirty = computed(() => Boolean(page.value) && JSON.stringify({ ...form }) !== JSON.stringify(typed(page.value)))

const adding = ref('')
const isAdding = ref(false)
const vFocus = { mounted: (element) => (element.querySelector('input') ?? element).focus() }
function stopAdding() {
  adding.value = ''
  isAdding.value = false
}
function add() {
  const amount = toNumber(adding.value)
  if (!(amount > 0)) return adding.value.trim() ? undefined : stopAdding()
  if (!form.amounts.includes(amount)) form.amounts = [...form.amounts, amount].sort((a, b) => a - b)
  stopAdding()
}
const remove = (amount) => (form.amounts = form.amounts.filter((kept) => kept !== amount))

const error = computed(() => {
  if (!page.value) return ''
  if (!form.amounts.length && !form.allow_custom) return __('Offer at least one amount, or let the buyer write theirs.')
  if (form.allow_custom && !(toNumber(form.min) > 0)) return __('Write the smallest amount.')
  if (form.allow_custom && !(toNumber(form.max) >= toNumber(form.min))) return __('The largest amount must be above the smallest one.')
  if (form.valid_months.trim() && !(toNumber(form.valid_months) > 0)) return __('Write a number of months, or nothing.')
  return ''
})
// « 25 – 150 »: what the shops and the page's head say in place of a price.
const priceRange = computed(() => {
  const offered = form.amounts.length ? form.amounts : [toNumber(form.min), toNumber(form.max)]
  const ends = offered.filter((amount) => amount > 0)
  if (!ends.length) return ''
  const [low, high] = [Math.min(...ends), Math.max(...ends)]
  return low === high ? bareMoney(low) : `${bareMoney(low)} – ${bareMoney(high)}`
})
const years = computed(() => {
  const months = toNumber(form.valid_months)
  if (!(months > 0)) return __('Empty: a card has no end.')
  return months % 12 ? '' : months === 12 ? __('That is 1 year.') : __('That is {0} years.', [months / 12])
})

async function save() {
  if (error.value) return false
  const values = { amounts: form.amounts, allow_custom: form.allow_custom ? 1 : 0, valid_months: toNumber(form.valid_months) || 0 }
  if (form.allow_custom) Object.assign(values, { min: toNumber(form.min), max: toNumber(form.max) })
  const { data } = await cardsApi.attempt('save_gift_card_settings', { values: JSON.stringify(values) })
  if (data) show(data)
  return Boolean(data)
}
defineExpose({ isDirty, error, priceRange, save, discard: () => page.value && show(page.value) })

const sample = computed(() => form.amounts[Math.min(1, form.amounts.length - 1)] ?? 50)
const preview = useCardPreview(computed(() => page.value && { amount: sample.value }))

function openEmail() {
  pendingCustomerEmail.value = 'gift_card'
  openSettings('emails')
}
</script>

<template>
  <EmptyState v-if="request.error && !page" compact icon="lucide-triangle-alert" :title="__('The gift card settings could not be read')" :description="errorMessage(request.error)">
    <Button :label="__('Try again')" @click="request.reload()" />
  </EmptyState>
  <Skeleton v-else-if="!page" class="h-72 w-full rounded-xl" />

  <template v-else>
    <ProductSection v-show="shows('amounts')" :title="__('Amounts', null, 'A gift card')" :hint="__('The price of this product is the amount chosen.')">
      <template v-if="page.cards" #actions>
        <RouterLink class="neo-textlink" to="/gift-cards">{{ page.cards === 1 ? __('See the card sold') : __('See the {0} cards sold', [count(page.cards)]) }}</RouterLink>
      </template>
      <p id="card-amounts" class="neo-help mb-1 mt-0">{{ __('Amounts offered') }} ({{ symbolFor(page.currency) }})</p>
      <div class="neo-tagfield" role="group" aria-labelledby="card-amounts">
        <span v-for="amount in form.amounts" :key="amount" class="neo-tag tabular-nums">
          {{ asTyped(amount) }}
          <button type="button" class="neo-tag__cross" :disabled="saving" :aria-label="__('Remove {0}', [fullMoney(amount, page.currency)])" @click="remove(amount)">
            <span class="lucide-x size-3" aria-hidden="true" />
          </button>
        </span>
        <TextInput v-if="isAdding" v-model="adding" v-focus class="w-24" inputmode="decimal" :aria-label="__('Amount to add')" @keydown.enter.prevent="add" @keydown.esc.stop="stopAdding" @blur="add" />
        <button v-else-if="form.amounts.length < AMOUNTS_AT_MOST" type="button" class="neo-tagfield__add" :disabled="saving" :aria-label="__('Add an amount')" @click="isAdding = true">
          <span class="lucide-plus size-4" aria-hidden="true" />
        </button>
      </div>

      <label class="neo-row mt-4">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('Another amount') }}</span>
          <span class="neo-line__meta">{{ __('The buyer writes the amount of their choice.') }}</span>
        </span>
        <Switch v-model="form.allow_custom" size="sm" :disabled="saving" :aria-label="__('Another amount')" />
      </label>
      <div class="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-3">
        <label v-for="[field, label] in form.allow_custom ? [['min', __('At least')], ['max', __('At most')]] : []" :key="field" class="neo-help block">
          {{ label }}
          <TextInput v-model="form[field]" class="mt-1 w-full" inputmode="decimal" :disabled="saving">
            <template #prefix><span class="text-ink-gray-6">{{ symbolFor(page.currency) }}</span></template>
          </TextInput>
        </label>
        <label class="neo-help block">
          {{ __('Valid for', null, 'A gift card') }}
          <TextInput v-model="form.valid_months" class="mt-1 w-full" inputmode="numeric" :disabled="saving">
            <template #suffix><span class="text-ink-gray-6">{{ __('months') }}</span></template>
          </TextInput>
          <span v-if="years" class="neo-line__meta mt-1 block">{{ years }}</span>
        </label>
      </div>
      <p v-if="error" class="neo-error" role="alert">{{ error }}</p>
      <p class="neo-help mb-0 mt-3">{{ __('A card already sold keeps its amount and its date.') }}</p>
    </ProductSection>

    <ProductSection v-show="shows('card')" :title="__('The card', null, 'Gift card')" :hint="__('It draws itself, with the logo and the colour of the shop that sells it.')">
      <template #actions>
        <Button variant="subtle" size="md" :label="__('Change the model')" @click="openSettings('gift-cards')" />
      </template>
      <div class="flex flex-wrap items-center gap-x-6 gap-y-4">
        <GiftCardDrawing v-if="preview" class="w-72 max-sm:w-full" :drawing="preview.drawing" />
        <Skeleton v-else class="aspect-[640/400] w-72 rounded-xl max-sm:w-full" />
        <div class="min-w-0 flex-1 basis-52">
          <p class="neo-line__name m-0">{{ __('Model « {0} »', [CARD_MODELS[page.model]]) }}</p>
          <p class="neo-line__meta m-0 mt-1">{{ __('The amount and the drawing change with what the buyer chooses.') }}</p>
        </div>
      </div>
    </ProductSection>

    <ProductSection v-show="shows('sending')" :title="__('Sending', null, 'A gift card')" :hint="__('By email, never shipped.')">
      <div class="neo-row">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('The email « Your gift card »') }}</span>
          <span class="neo-line__meta">{{ page.own_email ? __('Your shop sends its own: {0}.', [page.own_email]) : __('It leaves as soon as the order is paid, with the code.') }}</span>
        </span>
        <Button v-if="!page.own_email" variant="subtle" size="md" icon-right="lucide-arrow-right rtl:-scale-x-100" :label="__('See the email')" @click="openEmail" />
      </div>
    </ProductSection>
  </template>
</template>
