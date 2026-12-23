<!-- //// Neoffice — added file (no upstream equivalent).
     One question about a product: what was asked, the answer the merchant writes, and beside it the product and the person.
     The answer leaves by email. Shown on the product's page only when the merchant says so, case by case. -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Skeleton, Switch, Textarea, toast } from 'frappe-ui'
import EmptyState from '../EmptyState.vue'
import NeoDrawer from '../neo/NeoDrawer.vue'
import Thumb from '../Thumb.vue'
import QuestionActions from './QuestionActions.vue'
import QuestionWords from './QuestionWords.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count, fullMoney, shortDateTime } from '../../data/format'
import { __ } from '../../data/translation'
import { confirmLeave } from '../../utils/confirmLeave'
import { useIsMobile } from '../../utils/useIsMobile'

const props = defineProps({ name: { type: String, required: true } })
const open = defineModel('open', { type: Boolean, required: true })
const emit = defineEmits(['changed'])

const isMobile = useIsMobile()
const request = useAdminRead('questions.get_question', { params: () => ({ name: props.name }), quiet: true })
const question = ref(null)
const answer = ref('')
const isShown = ref(false)

// A first answer opens on its greeting and its close, the cursor's place between them; the next ones are a conversation.
const opening = computed(() => {
  const { tab, greeting, close } = question.value ?? {}
  return tab === 'to_answer' ? `${greeting}\n\n\n\n${close}` : ''
})
function show(data) {
  question.value = data
  answer.value = opening.value
  isShown.value = data.on_product_page
}
watch(() => request.data, (data) => data && show(data), { immediate: true })
// A computer opens with the cursor on the empty line, ready to write; a phone waits for a tap before its keyboard.
watch(
  question,
  async (data, before) => {
    if (!data || before || isMobile.value || !opening.value) return
    await nextTick()
    const field = document.getElementById('question-answer')
    const place = data.greeting.length + 2
    field?.focus()
    field?.setSelectionRange(place, place)
  },
  { immediate: true },
)

const isWritten = computed(() => answer.value.trim() !== opening.value.trim())
const isAnswered = computed(() => question.value.exchange.some((reply) => reply.sent))

const busy = ref('')
const ACTIONS = Object.fromEntries(
  ['answer_question', 'set_on_product_page', 'make_ticket', 'release_question', 'close_question'].map((method) => [
    method,
    useAdminAction(`questions.${method}`, { quiet: true }),
  ]),
)
async function act(method, params, done) {
  if (busy.value) return
  busy.value = method
  try {
    const data = await ACTIONS[method].submit({ name: props.name, ...params })
    emit('changed')
    if (done) toast.success(done)
    return data
  } catch (error) {
    toast.error(errorMessage(error))
  } finally {
    busy.value = ''
  }
}

async function send() {
  const sent = await act(
    'answer_question',
    { answer: answer.value.trim(), on_product_page: isShown.value ? 1 : 0 },
    __('Answer sent to {0}', [question.value.person.email]),
  )
  if (sent) open.value = false
}

// Before the answer is sent the switch waits with it; afterwards it acts on the page at once.
async function toggleShown(value) {
  isShown.value = value
  if (!question.value.can_publish) return
  const data = await act('set_on_product_page', { shown: value ? 1 : 0 }, value ? __('Shown on the page of the product') : __('Taken off the page of the product'))
  isShown.value = data ? data.on_product_page : !value
}

async function makeTicket() {
  const data = await act('make_ticket', {}, __('The question is now a ticket'))
  if (data) show(data)
}
async function release() {
  const data = await act('release_question', {}, __('The question waits for your answer'))
  if (data) show(data)
}
async function markDone() {
  if (await act('close_question', {}, __('Question closed'))) open.value = false
}

const beforeClose = () =>
  isWritten.value ? confirmLeave(__('Leave without sending?'), __('Your answer is not sent, and what you wrote is lost.')) : true

const orders = computed(() => {
  const summary = question.value.person.summary
  if (!summary?.orders) return ''
  const placed = summary.orders === 1 ? __('1 order') : __('{0} orders', [count(summary.orders)])
  return summary.spent ? `${placed}, ${fullMoney(summary.spent, summary.currency)}` : placed
})
const inStock = computed(() => {
  const { quantity, unit } = question.value.product
  if (quantity == null) return ''
  if (unit) return `${count(quantity)} ${unit}`
  return quantity === 1 ? __('1 piece') : __('{0} pieces', [count(quantity)])
})
const author = (reply) => (reply.sent ? reply.by || __('You') : question.value.person.name)
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Question about a product')" :title="question?.headline || (request.error ? __('This question cannot be shown') : '…')" :before-close="beforeClose">
    <EmptyState v-if="request.error && !question" icon="lucide-search-x" :title="errorMessage(request.error)" />
    <div v-else-if="!question" class="flex flex-col gap-4" aria-hidden="true">
      <Skeleton class="h-16 w-full rounded-xl" />
      <Skeleton class="h-56 w-full rounded-xl" />
    </div>

    <template v-else>
      <p class="neo-line__meta mb-1.5 mt-0">{{ [question.person.name, shortDateTime(question.creation)].filter(Boolean).join(' · ') }}</p>
      <QuestionWords :text="question.text" />

      <p v-if="question.held_for" class="neo-note mt-4">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __('Held back: it looks written by a script ({0}).', [question.held_for]) }}</span>
      </p>

      <template v-if="question.exchange.length">
        <p class="neo-eyebrow neo-section">{{ __('The exchange', null, 'Answers to a question') }}</p>
        <div v-for="(reply, index) in question.exchange" :key="index" class="neo-row !block !py-3">
          <p class="neo-line__meta mb-1 mt-0">{{ [author(reply), shortDateTime(reply.on)].filter(Boolean).join(' · ') }}</p>
          <QuestionWords :text="reply.text" />
        </div>
      </template>

      <template v-if="question.can_answer">
        <label class="neo-eyebrow neo-section block" for="question-answer">{{ isAnswered ? __('Write again') : __('Your answer') }}</label>
        <Textarea id="question-answer" v-model="answer" class="w-full resize-none [field-sizing:content]" :class="isAnswered ? '!min-h-24' : '!min-h-44'" :rows="isAnswered ? 4 : 8" dir="auto" />
      </template>
      <p v-else-if="question.ticket" class="neo-note mt-4">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __('The exchange goes on in the ticket {0}.', [question.ticket]) }}</span>
      </p>
      <p v-else-if="!question.held_for" class="neo-note mt-4">
        <span class="lucide-phone mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __('This person left no email address: call back.') }}</span>
      </p>

      <div v-if="question.item_code && (question.can_answer || question.can_publish)" class="neo-card mt-4 flex items-center gap-4 !px-5 !py-3.5">
        <span class="min-w-0 flex-1">
          <label class="neo-line__name block" for="question-shown">{{ __('Show it on the page of the product too') }}</label>
          <span class="neo-line__meta block">{{ __('The question and the answer, without the name or the email of the person.') }}</span>
        </span>
        <Switch id="question-shown" :model-value="isShown" :disabled="busy === 'set_on_product_page'" @update:model-value="toggleShown" />
      </div>
      <QuestionActions v-if="isMobile" class="mb-6 mt-5" v-bind="{ question, isWritten, busy }" @send="send" @done="markDone" @release="release" @ticket="makeTicket" />
    </template>

    <template #rail>
      <template v-if="question">
        <template v-if="question.product">
          <p class="neo-eyebrow mb-3 mt-0">{{ __('The product') }}</p>
          <RouterLink :to="`/products/${encodeURIComponent(question.product.style)}`" class="neo-rail__title block pe-8 hover:underline" dir="auto">{{ question.product.title }}</RouterLink>
          <p v-if="question.product.option" class="neo-line__meta m-0">{{ question.product.option }}</p>
          <Thumb :image="question.product.image" :name="question.product.title" size="mb-3 mt-4 h-[120px] w-24 !rounded-xl" />
          <dl class="m-0">
            <div v-if="question.product.price.amount != null" class="neo-row justify-between">
              <dt>{{ __('Price') }}</dt>
              <dd class="m-0 text-end tabular-nums">{{ fullMoney(question.product.price.amount, question.product.price.currency) }}</dd>
            </div>
            <div v-if="inStock" class="neo-row justify-between">
              <dt>{{ __('In stock') }}</dt>
              <dd class="m-0 text-end tabular-nums">{{ inStock }}</dd>
            </div>
          </dl>
        </template>
        <p class="neo-eyebrow mb-2" :class="question.product ? 'mt-6' : 'mt-0'">{{ __('The person', null, 'Who asked a question') }}</p>
        <div class="flex flex-col gap-1 break-words text-base">
          <RouterLink v-if="question.person.customer" :to="`/customers/${encodeURIComponent(question.person.customer)}`" class="text-ink-gray-9 hover:underline" dir="auto">{{ question.person.name }}</RouterLink>
          <span v-else class="text-ink-gray-9" dir="auto">{{ question.person.name }}</span>
          <a v-if="question.person.email" class="text-ink-gray-6 hover:underline" :href="`mailto:${question.person.email}`" dir="ltr">{{ question.person.email }}</a>
          <a v-if="question.person.phone" class="text-ink-gray-6 hover:underline" :href="`tel:${question.person.phone.replace(/[^\d+]/g, '')}`" dir="ltr">{{ question.person.phone }}</a>
          <span v-if="orders" class="text-ink-gray-6">{{ orders }}</span>
        </div>
        <QuestionActions v-if="!isMobile" class="mt-auto pt-4" v-bind="{ question, isWritten, busy }" @send="send" @done="markDone" @release="release" @ticket="makeTicket" />
      </template>
    </template>
  </NeoDrawer>
</template>
