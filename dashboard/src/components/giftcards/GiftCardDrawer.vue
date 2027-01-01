<!-- //// Neoffice — added file (no upstream equivalent).
     One gift card (design board 12): its drawing, what is left, what happened to it. Its date and its customer are saved as
     they are changed; its balance is moved by orders and by the till only. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, DatePicker, Skeleton, TextInput, toast } from 'frappe-ui'
import EmptyState from '../EmptyState.vue'
import NeoDrawer from '../neo/NeoDrawer.vue'
import NeoMeter from '../neo/NeoMeter.vue'
import NeoQuestion from '../neo/NeoQuestion.vue'
import GiftCardCustomer from './GiftCardCustomer.vue'
import GiftCardDrawing from './GiftCardDrawing.vue'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { bareMoney, count, fullMoney, longDate, shortDateTime } from '../../data/format'
import { CARD_SOURCES, DAY_FORMAT, cardShare, cardState, cardsApi, cardsChanged } from '../../data/neoGiftCards'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'
import { createWriteQueue } from '../../utils/sequence'

const props = defineProps({ cardRef: { type: String, required: true } })
const open = defineModel('open', { type: Boolean, required: true })

const request = useAdminRead('gift_cards.get_gift_card', { params: () => ({ ref: props.cardRef }), quiet: true })
const card = ref(null)
const code = ref('')
const day = ref('')
const customer = ref('')
function show(data) {
  card.value = data
  day.value = data.valid_upto ?? ''
  customer.value = data.customer ?? ''
}
watch(() => request.data, (data) => data && show(data), { immediate: true })

const busy = ref('')
// The day and the customer share one request, so their writes wait their turn: a second one would abort the first.
const queueWrite = createWriteQueue()
async function act(key, method, params, done) {
  busy.value = key
  const asked = { ref: props.cardRef, ...params }
  const { data } = await queueWrite(() => cardsApi.attempt(method, asked))
  if (busy.value === key) busy.value = ''
  if (!data) return card.value && show(card.value)
  if (data.moves) {
    show(data)
    cardsChanged()
  }
  if (done) toast.success(done)
  return data
}

const canPay = computed(() => ['new', 'started'].includes(card.value?.state))
const isOff = computed(() => card.value?.state === 'off')
const saveDay = (value) => (value ?? '') !== (card.value.valid_upto ?? '') && act('day', 'save_gift_card', { values: JSON.stringify({ valid_upto: value || '' }) }, __('Saved'))
const saveCustomer = (value) => (value ?? '') !== (card.value.customer ?? '') && act('customer', 'save_gift_card', { values: JSON.stringify({ customer: value || '' }) }, __('Saved'))

// Asked for on purpose, and written on the card: who reads a code can spend it.
async function readCode() {
  const data = await act('code', 'read_gift_card_code')
  if (!data) return
  code.value = data.code
  request.reload()
}
async function copyCode() {
  await navigator.clipboard.writeText(code.value)
  toast.success(__('Copied'))
}

// The tab is opened by the click itself: opened after the answer, the browser would stop it.
async function print() {
  const sheet = window.open('', '_blank')
  const data = await act('print', 'get_gift_card_sheet')
  if (!data) return sheet?.close()
  if (sheet) {
    sheet.opener = null
    sheet.location = data.url
  } else window.location.assign(data.url)
  request.reload()
}

async function toggle() {
  if (isOff.value) return act('state', 'set_gift_card_enabled', { enabled: 1 }, __('Switched on again'))
  const confirmed = await askConfirm({
    title: __('Switch off this card?'),
    message: __('Nobody can pay with it any more. Its balance stays, and you can switch it back on.'),
    confirmLabel: __('Switch off'),
    cancelLabel: __('Cancel'),
  })
  if (confirmed) act('state', 'set_gift_card_enabled', { enabled: 0 }, __('Switched off', null, 'A gift card'))
}

const isSending = ref(false)
const email = ref('')
function askEmail() {
  email.value = card.value.email ?? ''
  isSending.value = true
}
async function send() {
  if (await act('email', 'email_gift_card', { email: email.value.trim() }, __('Email sent to {0}', [email.value.trim()]))) isSending.value = false
}
const wasSent = computed(() => card.value?.moves.some((move) => move.kind === 'emailed'))

const ICONS = {
  sold: 'lucide-gift',
  given: 'lucide-gift',
  spent: 'lucide-shopping-cart',
  given_back: 'lucide-undo-2',
  taken_again: 'lucide-redo-2',
  sale_back: 'lucide-undo-2',
  taken_back: 'lucide-undo-2',
  imported: 'lucide-upload',
  emailed: 'lucide-mail',
  date: 'lucide-calendar',
  customer: 'lucide-user',
  off: 'lucide-ban',
  on: 'lucide-check',
  read: 'lucide-eye',
}
const TITLES = {
  sold: (move) => (move.document ? __('Sold, invoice {0}', [move.document]) : __('Sold', null, 'A gift card')),
  spent: (move) => (move.source === 'till' ? __('Till receipt {0}', [move.document]) : __('Order {0}', [move.document])),
  given_back: (move) => __('Given back, order {0}', [move.document]),
  taken_again: (move) => __('Taken again, credit note {0} cancelled', [move.credit_note]),
}
const moveTitle = (move) => (move.document && TITLES[move.kind] ? TITLES[move.kind](move) : move.kind === 'sold' ? TITLES.sold(move) : move.text)
const moveMeta = (move) => [CARD_SOURCES[move.source], shortDateTime(move.at), move.by].filter(Boolean).join(' · ')
const signed = (change) => `${change < 0 ? '−' : '+'} ${fullMoney(Math.abs(change))}`

const facts = computed(() => {
  const { source, date, uses, vat, reason } = card.value
  return [
    [source === 'given' || source === 'imported' ? __('Origin', null, 'A gift card') : __('Sold', null, 'A gift card'), CARD_SOURCES[source] ?? '—'],
    [__('On', null, 'The day of a sale'), longDate(date)],
    reason && [__('Reason'), reason],
    [__('Used', null, 'How many times'), uses === 1 ? __('once') : uses ? __('{0} times', [count(uses)]) : __('never')],
    vat && [__('VAT'), vat === 'at_sale' ? __('at the sale') : __('when it is used')],
  ].filter(Boolean)
})
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Gift card')" :title="card?.customer_name || card?.code || '…'">
    <EmptyState v-if="request.error && !card" icon="lucide-search-x" :title="__('This card cannot be shown')" :description="errorMessage(request.error)" />
    <div v-else-if="!card" class="flex flex-col gap-4" aria-hidden="true">
      <Skeleton class="h-44 w-full rounded-xl" />
      <Skeleton class="h-64 w-full rounded-xl" />
    </div>

    <template v-else>
      <div class="flex flex-wrap items-center gap-x-6 gap-y-5">
        <GiftCardDrawing class="w-48 max-sm:w-full" :drawing="card.drawing" />
        <div class="min-w-0 flex-1 basis-56">
          <p class="neo-eyebrow m-0">{{ __('Balance', null, 'Left on a gift card') }}</p>
          <p class="neo-balance">{{ fullMoney(card.balance) }}</p>
          <p class="neo-line__meta m-0 mb-3">{{ __('of {0}', [fullMoney(card.value)], 'What a gift card was sold for') }}</p>
          <NeoMeter :share="cardShare(card)" />
        </div>
      </div>

      <p class="neo-eyebrow neo-section">{{ __('What happened', null, 'A gift card') }}</p>
      <ol class="m-0 list-none p-0">
        <li v-for="(move, index) in card.moves" :key="index" class="neo-row !min-h-16 max-sm:flex-wrap">
          <span class="neo-move" aria-hidden="true"><span :class="[ICONS[move.kind] ?? 'lucide-info', 'size-[18px]']" /></span>
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block break-words">{{ moveTitle(move) }}</span>
            <span class="neo-line__meta block">{{ moveMeta(move) }}</span>
          </span>
          <span v-if="move.change" class="shrink-0 whitespace-nowrap font-bold tabular-nums">{{ signed(move.change) }}</span>
          <span v-if="move.change" class="neo-line__meta w-24 shrink-0 text-end tabular-nums max-sm:hidden">
            <template v-if="move.left != null">{{ __('{0} left', [bareMoney(move.left)], 'What stays on a gift card') }}</template>
          </span>
        </li>
      </ol>

      <template v-if="card.state !== 'taken_back'">
        <p class="neo-eyebrow neo-section">{{ __('Settings of the card') }}</p>
        <div class="neo-field-grid neo-field-grid--stack">
          <label class="neo-help block">
            {{ __('Valid until', null, 'Gift card') }}
            <DatePicker class="mt-1 w-full" :format="DAY_FORMAT" :placeholder="__('No end', null, 'A gift card')" :model-value="day" :disabled="busy === 'day'" @update:model-value="saveDay" />
          </label>
          <label class="neo-help block">
            {{ __('Customer') }}
            <GiftCardCustomer class="mt-1" :model-value="customer" :name="card.customer_name ?? ''" :disabled="busy === 'customer'" @update:model-value="saveCustomer" />
          </label>
        </div>
      </template>
      <p class="neo-note mt-4">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __('The balance is not changed by hand: only an order, a cancellation or the till moves it.') }}</span>
      </p>
    </template>

    <template #rail>
      <p class="neo-eyebrow mb-3 mt-0">{{ __('This card') }}</p>
      <template v-if="card">
        <p class="neo-rail__title pe-8">{{ card.code }}</p>
        <span class="neo-pill self-start" :class="`neo-pill--${cardState(card.state).pill}`">{{ cardState(card.state).label }}</span>
        <dl class="m-0 mt-3">
          <div v-for="[label, value] in facts" :key="label" class="neo-row justify-between">
            <dt>{{ label }}</dt>
            <dd class="m-0 min-w-0 break-words text-end">{{ value }}</dd>
          </div>
        </dl>
        <div class="neo-row">
          <template v-if="code">
            <code class="min-w-0 flex-1 break-all text-base-semibold tracking-wide">{{ code }}</code>
            <Button variant="ghost" size="md" icon="lucide-copy" :label="__('Copy the code')" @click="copyCode" />
          </template>
          <button v-else type="button" class="neo-textlink inline-flex items-center gap-2" :disabled="busy === 'code'" @click="readCode">
            <span class="lucide-eye size-4" aria-hidden="true" />{{ __('See the whole code') }}
          </button>
        </div>
        <div class="mt-auto flex flex-col gap-2 pt-4">
          <template v-if="canPay">
            <Button variant="solid" theme="gray" size="md" icon-left="lucide-send" :label="wasSent ? __('Send the email again') : __('Send by email')" @click="askEmail" />
            <Button variant="outline" size="md" icon-left="lucide-printer" :label="__('Print the card')" :loading="busy === 'print'" @click="print" />
          </template>
          <Button v-if="canPay" variant="ghost" theme="red" size="md" :label="__('Switch off')" :loading="busy === 'state'" @click="toggle" />
          <Button v-else-if="isOff" variant="outline" size="md" :label="__('Switch back on')" :loading="busy === 'state'" @click="toggle" />
        </div>
      </template>
    </template>
  </NeoDrawer>

  <NeoQuestion
    v-model:open="isSending"
    :eyebrow="__('Gift card')"
    :title="__('Send the card by email')"
    :action="__('Send')"
    :loading="busy === 'email'"
    :disabled="!email.trim()"
    @submit="send"
  >
    <label class="neo-help block">
      {{ __('Email') }}
      <TextInput v-model="email" class="mt-1 w-full" type="email" autocapitalize="off" spellcheck="false" />
    </label>
    <p class="neo-help mb-0 mt-3">{{ __('The email holds the card, its code and its date. Whoever has the code can pay with it.') }}</p>
  </NeoQuestion>
</template>
