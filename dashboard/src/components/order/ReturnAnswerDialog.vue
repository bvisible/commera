<!-- //// Neoffice — added file (no upstream equivalent). « Answer the request » (design board 11/m4): only what the store can do
     is offered. A refusal, or an exchange given up for the money, is the same window with the word alone. -->
<script setup>
import { computed, reactive, watch } from 'vue'
import { TabButtons, Textarea } from 'frappe-ui'
import NeoQuestion from '../neo/NeoQuestion.vue'
import { __ } from '../../data/translation'
import { confirmLeave } from '../../utils/confirmLeave'
import {
  actionOf,
  answerOf,
  canRefundInstead,
  draftAnswer,
  eyebrowOf,
  isSoldOut,
  neverCameBack,
  offersOf,
  owedText,
  refundInsteadText,
} from './returnRequest'

const props = defineProps({
  request: { type: Object, required: true },
  refuses: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  // What the server refused of the last answer.
  refusal: { type: String, default: '' },
})
const open = defineModel('open', { type: Boolean, required: true })
const emit = defineEmits(['answer'])

const OFFERS = { exchange: __('The exchange', null, 'Answers to a question'), refund: __('The refund', null, 'Return') }
const PAYERS = [
  { value: 'shop', label: __('The shop') },
  { value: 'customer', label: __('The customer', null, 'Return') },
]
const LABELS = {
  swiss_post: __('Swiss Post'),
  own: __('My PDF', null, 'Return label'),
  none: __('None', null, 'Return label'),
}
const choicesOf = (values, words) => values.map((value) => ({ value, label: words[value] }))

const form = reactive({ wish: '', paid_by: '', label_kind: '', word: '' })
watch(open, (isOpen) => isOpen && Object.assign(form, draftAnswer(props.request)), { immediate: true })
// Read again after a refusal, the request may offer less than what was chosen.
watch(() => props.request, (request) => Object.assign(form, draftAnswer(request, form)))

// An accepted exchange becomes a refund: who pays and which label stay what they were.
const givesUp = computed(() => !props.refuses && canRefundInstead(props.request))

const rows = computed(() =>
  [
    { field: 'wish', title: __('You offer'), options: choicesOf(offersOf(props.request), OFFERS) },
    { field: 'paid_by', title: __('The return is paid by'), options: PAYERS },
    { field: 'label_kind', title: __('The label', null, 'Return label'), options: form.paid_by === 'shop' ? choicesOf(props.request.label_choices, LABELS) : [] },
  ].filter((row) => row.options.length > 1),
)

function submit() {
  const word = form.word.trim()
  if (props.refuses) emit('answer', { accepted: 0, word })
  else emit('answer', givesUp.value ? { accepted: 1, wish: 'refund', word } : answerOf(form))
}

const example = computed(() => {
  if (!props.refuses) return __('Sorry about this item.')
  return neverCameBack(props.request) ? __('The item never reached us.') : __('The item was used.')
})

function keepWords() {
  if (props.loading) return false
  if (!form.word.trim()) return true
  return confirmLeave(__('Discard changes?'), __('What you entered here is not saved.'), __('Discard'))
}
</script>

<template>
  <NeoQuestion
    v-model:open="open"
    :eyebrow="eyebrowOf(request)"
    :title="__('Answer the request')"
    :action="actionOf(request, form.wish, refuses)"
    :loading="loading"
    :before-close="keepWords"
    @submit="submit"
  >
    <div class="grid gap-[18px]">
      <p v-if="givesUp" class="m-0 text-p-sm text-ink-gray-7">{{ refundInsteadText(request) }}</p>
      <p v-else-if="refuses && neverCameBack(request)" class="m-0 text-p-sm text-ink-gray-7">
        {{ owedText(request) }}
      </p>
      <template v-else-if="!refuses">
        <p v-if="isSoldOut(request)" class="m-0 text-p-sm text-ink-gray-7">{{ __('The new item is sold out. Offer a refund instead.') }}</p>
        <div v-for="row in rows" :key="row.field">
          <p :id="`return-${row.field}`" class="m-0 mb-2 text-base-medium text-ink-gray-8">{{ row.title }}</p>
          <TabButtons v-model="form[row.field]" fluid :aria-labelledby="`return-${row.field}`" :options="row.options" />
        </div>
      </template>
      <div>
        <p id="return-word" class="m-0 mb-2 text-base-medium text-ink-gray-8">{{ __('A word for {0}', [request.person]) }}</p>
        <Textarea
          v-model="form.word"
          aria-labelledby="return-word"
          :placeholder="example"
          :rows="3"
          maxlength="1000"
        />
        <p v-if="refuses" class="neo-help m-0 mt-1.5">{{ __('{0} receives your answer by e-mail.', [request.person]) }}</p>
      </div>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
    </div>
  </NeoQuestion>
</template>
