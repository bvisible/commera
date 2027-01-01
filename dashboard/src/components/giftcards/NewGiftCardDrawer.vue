<!-- //// Neoffice — added file (no upstream equivalent).
     A card the shop gives without a sale: a thank you, an apology. It is a discount when it is used, never a sale, so the
     reason is asked and stays written on the card with the name of who gave it. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { Button, DatePicker, TextInput } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import GiftCardCustomer from './GiftCardCustomer.vue'
import GiftCardDrawing from './GiftCardDrawing.vue'
import { newRequestKey, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { fullMoney, longDate, symbolFor } from '../../data/format'
import { DAY_FORMAT, asTyped, cardsApi, cardsChanged, toNumber, useCardPreview } from '../../data/neoGiftCards'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const AMOUNTS = [25, 50, 100, 150]

const emit = defineEmits(['created'])
const open = defineModel('open', { type: Boolean, required: true })

const settings = useAdminRead('gift_cards.get_gift_card_settings', { quiet: true })
const amounts = computed(() => (settings.data?.amounts.length ? settings.data.amounts.slice(0, 6) : AMOUNTS))

const form = reactive({ amount: '', reason: '', customer: '', email: '', valid_upto: '' })
const usualEnd = computed(() => settings.data?.new_end ?? '')
watch(usualEnd, (day) => (form.valid_upto = day))
const isDirty = computed(() => Boolean(form.amount || form.reason.trim() || form.customer || form.email.trim() || form.valid_upto !== usualEnd.value))

const amount = computed(() => toNumber(form.amount))
const missing = computed(() => ({
  amount: amount.value > 0 ? '' : __('Write the amount of the card.'),
  reason: form.reason.trim() ? '' : __('Say why the card is given: it stays written on it.'),
}))
const isReady = computed(() => !missing.value.amount && !missing.value.reason)
const wasTried = ref(false)
const refusal = ref('')
watch(form, () => (refusal.value = ''))

// The address of the customer is proposed; one typed by hand is left as it is.
let proposed = ''
function pickCustomer(row) {
  if (form.email && form.email !== proposed) return
  proposed = row?.description ?? ''
  form.email = proposed
}

const preview = useCardPreview(computed(() => (amount.value > 0 ? { amount: amount.value } : { amount: amounts.value[0] })))

async function beforeClose() {
  if (!isDirty.value) return true
  return askConfirm({
    title: __('Discard this card?'),
    message: __('Nothing is created yet: what you typed will be lost.'),
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
}
async function cancel() {
  if (await beforeClose()) open.value = false
}

const isSaving = ref(false)
const requestKey = newRequestKey()
async function submit() {
  wasTried.value = true
  if (!isReady.value || isSaving.value) return
  isSaving.value = true
  const { data, error } = await cardsApi.attempt(
    'give_gift_card',
    {
      amount: amount.value,
      reason: form.reason.trim(),
      customer: form.customer || undefined,
      email: form.email.trim() || undefined,
      valid_upto: form.valid_upto === usualEnd.value ? undefined : form.valid_upto || '',
      request_key: requestKey,
    },
    { quiet: true },
  )
  isSaving.value = false
  if (error) return (refusal.value = errorMessage(error))
  cardsChanged()
  open.value = false
  emit('created', data.ref)
}

const summary = computed(() => [
  [__('Value', null, 'What a gift card was sold for'), amount.value > 0 ? fullMoney(amount.value) : '—'],
  [__('Valid until', null, 'Gift card'), form.valid_upto ? longDate(form.valid_upto) : __('No end', null, 'A gift card')],
  [__('Sent to', null, 'The email of a gift card'), form.email.trim() || __('nobody')],
])
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Creation')" :title="__('Give a gift card')" :before-close="beforeClose">
    <form id="new-gift-card" @submit.prevent="submit">
      <p class="neo-eyebrow neo-section !mt-0">{{ __('The card', null, 'Gift card') }}</p>
      <label for="gift-amount" class="neo-help mb-1 block">{{ __('Amount') }} *</label>
      <div class="flex flex-wrap items-center gap-2">
        <TextInput id="gift-amount" v-model="form.amount" class="neo-short" inputmode="decimal" autocomplete="off" :aria-invalid="wasTried && Boolean(missing.amount)">
          <template #prefix><span class="text-ink-gray-6">{{ symbolFor(settings.data?.currency) }}</span></template>
        </TextInput>
        <button v-for="value in amounts" :key="value" type="button" class="neo-amount" :aria-pressed="value === amount" @click="form.amount = asTyped(value)">{{ asTyped(value) }}</button>
      </div>
      <span v-if="wasTried && missing.amount" class="neo-error" role="alert">{{ missing.amount }}</span>

      <label class="neo-help mt-4 block">
        {{ __('Reason') }} *
        <TextInput v-model="form.reason" class="mt-1 w-full" maxlength="140" :placeholder="__('A late delivery, a thank you…')" :aria-invalid="wasTried && Boolean(missing.reason)" />
        <span v-if="wasTried && missing.reason" class="neo-error" role="alert">{{ missing.reason }}</span>
      </label>
      <label class="neo-help mt-4 block max-w-xs">
        {{ __('Valid until', null, 'Gift card') }}
        <DatePicker v-model="form.valid_upto" :format="DAY_FORMAT" :placeholder="__('No end', null, 'A gift card')" class="mt-1 w-full" />
      </label>

      <p class="neo-eyebrow neo-section">{{ __('For whom') }}</p>
      <div class="neo-field-grid neo-field-grid--stack">
        <label class="neo-help block">
          {{ __('Customer') }}
          <GiftCardCustomer v-model="form.customer" class="mt-1" @picked="pickCustomer" />
        </label>
        <label class="neo-help block">
          {{ __('Email') }}
          <TextInput v-model="form.email" class="mt-1 w-full" type="email" autocapitalize="off" spellcheck="false" />
        </label>
      </div>
      <p class="neo-help mb-0 mt-2">{{ __('With an email, the card leaves at once. Without one, you print it or read its code.') }}</p>
      <p v-if="refusal" class="neo-error" role="alert">{{ refusal }}</p>
    </form>

    <template #rail>
      <p class="neo-eyebrow mb-3 mt-0">{{ __('What will be created') }}</p>
      <GiftCardDrawing v-if="preview" class="mb-3 me-8" :drawing="preview.drawing" />
      <dl class="m-0">
        <div v-for="[label, value] in summary" :key="label" class="neo-row justify-between">
          <dt>{{ label }}</dt>
          <dd class="m-0 min-w-0 break-words text-end">{{ value }}</dd>
        </div>
      </dl>
      <p class="neo-note mt-3">{{ __('Nobody pays for this card: it counts as a discount when it is used, never as a sale.') }}</p>
      <div class="mt-auto flex flex-col gap-2 pt-4">
        <Button variant="solid" theme="gray" size="md" type="submit" form="new-gift-card" :loading="isSaving" :label="form.email.trim() ? __('Create and send') : __('Create the card', null, 'Gift card')">
          <template #suffix><kbd class="neo-key">↵</kbd></template>
        </Button>
        <Button variant="outline" size="md" :label="__('Cancel')" @click="cancel">
          <template #suffix><kbd class="neo-key">Esc</kbd></template>
        </Button>
      </div>
    </template>
  </NeoDrawer>
</template>
