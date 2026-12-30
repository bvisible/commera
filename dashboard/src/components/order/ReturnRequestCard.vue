<!-- //// Neoffice — added file (no upstream equivalent). What a buyer sends back (design boards 11/m3 and m5) and the store's
     answer. An exchange stays here, with its four steps, until its parcel has left. -->
<script setup>
import { computed } from 'vue'
import { Button } from 'frappe-ui'
import FulfilmentItemRow from './FulfilmentItemRow.vue'
import Thumb from '../Thumb.vue'
import { erpnextLink } from '../../data/erpnext'
import { __ } from '../../data/translation'
import { orderRoute } from '../../ia/routes'
import {
  acceptText,
  canRefundInstead,
  deliveryLine,
  exchangeNote,
  headlineOf,
  isBack,
  isExchange,
  isSoldOut,
  isToSend,
  neverCameBack,
  newItemOf,
  paperOf,
  reserveText,
  stepsOf,
  whenOf,
} from './returnRequest'

const props = defineProps({
  request: { type: Object, required: true },
  itemsByDetail: { type: Object, required: true },
  currency: { type: String, default: undefined },
  busy: { type: Boolean, default: false },
  // What the server refused of the last answer.
  refusal: { type: String, default: '' },
})
defineEmits(['accept', 'change', 'refuse', 'receive'])

const itemOf = (line) => props.itemsByDetail[line.so_detail] ?? line
const wasBack = computed(() => isBack(props.request))
const toSend = computed(() => isToSend(props.request))
// An exchange that cannot be kept is not accepted as it is: the window offers the refund.
const soldOut = computed(() => isSoldOut(props.request))
const paper = computed(() => paperOf(props.request))
const reserved = computed(() => reserveText(props.request))
const problem = computed(() => props.refusal || props.request.label_error)
const canRefuse = computed(() => props.request.may_answer && !wasBack.value)
const refuseLabel = computed(() => (neverCameBack(props.request) ? __('It never came back') : __('Refuse', null, 'Return')))
const canChange = computed(() => props.request.may_answer && (props.request.status === 'requested' || canRefundInstead(props.request)))
</script>

<template>
  <section
    class="overflow-hidden rounded-5 border border-[color:var(--neo-accent-rim)] bg-surface-base"
    :aria-label="headlineOf(request)"
    data-return-request
  >
    <header class="flex min-h-11 items-center gap-2.5 px-4 py-2">
      <span class="size-[17px] shrink-0 text-ink-gray-7" :class="wasBack ? 'lucide-refresh-cw' : 'lucide-rotate-ccw'" aria-hidden="true" />
      <h2 class="min-w-0 flex-1 text-pretty text-base font-semibold text-ink-gray-9">{{ headlineOf(request) }}</h2>
      <span class="shrink-0 text-sm tabular-nums text-ink-gray-5">{{ whenOf(request) }}</span>
    </header>

    <ol v-if="wasBack" class="flex gap-2 border-t border-outline-gray-1 p-4">
      <li v-for="step in stepsOf(request)" :key="step.key" class="min-w-0 flex-1" :data-done="step.isDone">
        <span class="block h-1 rounded-full" :class="step.isDone ? 'bg-[color:var(--ink-gray-9)]' : 'bg-surface-gray-3'" aria-hidden="true" />
        <p class="mt-2 text-sm" :class="step.isDone ? 'font-medium text-ink-gray-9' : 'text-ink-gray-5'">
          {{ step.label }}<span class="sr-only"> · {{ step.isDone ? __('done', null, 'A step') : __('still to come', null, 'A step') }}</span>
        </p>
        <p class="text-xs text-ink-gray-5">{{ step.note }}</p>
      </li>
    </ol>

    <ul class="divide-y divide-outline-gray-1 border-t border-outline-gray-1">
      <template v-for="line in request.lines" :key="line.so_detail">
        <li v-if="isExchange(request) && line.exchange" class="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
          <Thumb :image="itemOf(line).image" :name="line.title" size="size-10" />
          <div class="min-w-0 flex-[1_1_11rem]">
            <p class="text-pretty text-base text-ink-gray-9">{{ itemOf(line).title }}</p>
            <p class="mt-0.5 text-sm text-ink-gray-6">{{ exchangeNote(request, line) }}</p>
          </div>
          <p class="flex min-w-0 items-center gap-2 text-base">
            <template v-if="line.exchange.from_label">
              <span class="min-w-0 rounded-4 bg-surface-gray-2 px-2 py-1 text-ink-gray-7">{{ line.exchange.from_label }}</span>
              <span class="lucide-arrow-right size-[15px] shrink-0 text-ink-gray-5 rtl:rotate-180" aria-hidden="true" />
              <span class="sr-only">{{ __('exchanged for') }}</span>
            </template>
            <span class="min-w-0 rounded-4 border border-[color:var(--ink-gray-9)] px-2 py-1 font-medium text-ink-gray-9">{{ newItemOf(line) }}</span>
          </p>
        </li>
        <FulfilmentItemRow
          v-else
          :item="itemOf(line)"
          :qty="line.qty"
          :currency="currency"
          :note="line.reason ? __('Reason: {0}', [line.reason]) : ''"
        />
      </template>
    </ul>

    <template v-if="!wasBack">
      <div v-if="request.word || request.photos.length" class="flex flex-wrap items-center gap-3 border-t border-outline-gray-1 px-4 py-3">
        <p v-if="request.word" class="min-w-0 flex-[1_1_11rem] whitespace-pre-line break-words text-p-sm text-ink-gray-7" dir="auto">{{ __('“{0}”', [request.word]) }}</p>
        <div v-if="request.photos.length" class="flex flex-wrap gap-2">
          <a
            v-for="(photo, index) in request.photos"
            :key="photo"
            :href="photo"
            target="_blank"
            rel="noopener"
            class="rounded-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-3"
          >
            <img :src="photo" :alt="__('Photo {0} of the buyer', [index + 1])" class="size-14 rounded-4 object-cover" />
          </a>
        </div>
      </div>
      <div class="grid gap-[7px] border-t border-outline-gray-1 px-4 py-3 text-sm text-ink-gray-7">
        <p class="flex items-start gap-2.5">
          <span class="lucide-tag size-4 shrink-0 text-ink-gray-6" aria-hidden="true" />
          <span class="min-w-0">{{ paper.text }} <strong class="font-medium text-ink-gray-9">{{ paper.payer }}</strong></span>
        </p>
        <p v-if="reserved" class="flex items-start gap-2.5">
          <span class="lucide-package size-4 shrink-0 text-ink-gray-6" aria-hidden="true" />
          <span class="min-w-0">{{ reserved }}</span>
        </p>
      </div>
    </template>

    <div v-if="problem" class="border-t border-outline-gray-1 px-4 py-3">
      <p class="neo-error m-0" role="alert">{{ problem }}</p>
    </div>

    <footer class="flex flex-wrap items-center justify-end gap-2 border-t border-outline-gray-1 px-4 py-3">
      <p class="min-w-0 flex-[1_1_14rem] text-sm text-ink-gray-6">{{ deliveryLine(request) }}</p>
      <div class="flex flex-wrap justify-end gap-2">
        <Button v-if="canRefuse" :label="refuseLabel" variant="subtle" theme="gray" :disabled="busy" @click="$emit('refuse')" />
        <Button v-if="canChange" :label="__('Change', null, 'Edit a choice')" :variant="soldOut ? 'solid' : 'subtle'" theme="gray" :disabled="busy" @click="$emit('change')" />
        <Button
          v-if="request.may_answer && request.status === 'requested' && !soldOut"
          :label="acceptText(request.wish)"
          variant="solid"
          theme="gray"
          :loading="busy"
          @click="$emit('accept')"
        />
        <Button
          v-if="request.may_answer && request.in_desk && request.status === 'accepted'"
          :label="__('Receive the return')"
          :variant="toSend ? 'subtle' : 'solid'"
          theme="gray"
          @click="$emit('receive')"
        />
        <Button v-if="wasBack && request.desk_record" :label="__('See the return')" variant="subtle" theme="gray" :href="erpnextLink('Customer Return', request.desk_record)" />
        <Button v-if="toSend" :label="__('Prepare the shipment')" variant="solid" theme="gray" :route="orderRoute(request.exchange.order)" />
      </div>
    </footer>
  </section>
</template>
