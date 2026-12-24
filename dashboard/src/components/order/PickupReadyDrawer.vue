<!-- //// Neoffice — added file (no upstream equivalent). « Order ready »: what is set aside at the pickup place, what is
     brought there from another stock, and the e-mail its buyer gets. Nothing is written before the button. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Skeleton, Textarea } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import PickupLines from './PickupLines.vue'
import { createAdminCaller } from '../../data/adminCaller'
import { newRequestKey, wasAborted } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count } from '../../data/format'
import { __ } from '../../data/translation'
import { sumLinesUnits } from './fulfilmentView'

const props = defineProps({
  order: { type: Object, required: true },
  // What was picked on the card, or null for everything left to prepare.
  items: { type: Array, default: null },
  itemsByDetail: { type: Object, required: true },
})
const emit = defineEmits(['done', 'stale'])
const open = defineModel('open', { type: Boolean, required: true })

const NOTE_MAX = 500
const { attempt } = createAdminCaller('fulfilment.')
const preview = ref(null)
const note = ref('')
const failure = ref('')
const isSaving = ref(false)
let requestKey = ''

const orderCall = () => ({
  sales_order: props.order.name,
  items: props.items ? JSON.stringify(props.items) : undefined,
})

watch(
  open,
  async (isShown) => {
    preview.value = null
    note.value = failure.value = ''
    if (!isShown) return
    requestKey = newRequestKey()
    await readPreview()
  },
  { immediate: true },
)

async function readPreview() {
  const { data, error } = await attempt('get_pickup_preview', orderCall(), { quiet: true })
  if (wasAborted(error)) return
  if (data) preview.value = data
  else failure.value = errorMessage(error)
}

const place = computed(() => props.order.pickup.place)
const person = computed(() => props.order.pickup.person || props.order.customer)
const email = computed(() => preview.value?.email ?? {})
const isTold = computed(() => Boolean(email.value.to && email.value.is_on))
const units = computed(() => sumLinesUnits(preview.value?.lines))
const isShort = computed(() => Boolean(preview.value?.lines.some((line) => line.short)))

const lines = computed(() =>
  (preview.value?.lines ?? []).map((line) => ({
    key: line.so_detail,
    item: props.itemsByDetail[line.so_detail] ?? { title: line.so_detail },
    qty: line.qty,
    isShort: line.short > 0,
    note: noteOf(line),
  })),
)

function noteOf(line) {
  if (line.short) return __('{0} missing: receive the goods or correct the stock.', [count(line.short)], 'Store pickup')
  if (line.moves.length) {
    return line.moves.map(({ qty, label }) => __('Transferred from another stock: {0} from « {1} »', [count(qty), label], 'Store pickup')).join(' · ')
  }
  const here = props.order.pickup.stock?.[line.so_detail]
  return here ? __('{0}, {1} in stock', [here.place, count(here.here)], 'Store pickup') : ''
}

const days = computed(() => {
  const hours = place.value?.hours
  if (!hours) return []
  return [
    ...hours.next_days,
    ...hours.closures.map((day) => ({ day, text: __('Closed', null, 'Opening hours') })),
  ]
})

const actionLabel = computed(() =>
  isTold.value && email.value.first_name ? __('Ready, tell {0}', [email.value.first_name], 'Store pickup') : __('Ready', null, 'Store pickup'),
)
const silence = computed(() => {
  if (!preview.value || isTold.value) return ''
  return email.value.to
    ? __('This e-mail is switched off in your settings: nobody is told.')
    : __('This order has no e-mail address: tell the customer yourself.')
})

async function confirm() {
  if (isSaving.value || !preview.value || isShort.value) return
  isSaving.value = true
  failure.value = ''
  const { data, error } = await attempt(
    'mark_pickup_ready',
    { ...orderCall(), note: note.value.trim() || undefined, request_key: requestKey },
    { quiet: true },
  )
  isSaving.value = false
  if (data) {
    emit('done', data)
    return
  }
  if (wasAborted(error)) return
  failure.value = errorMessage(error)
  emit('stale')
  await readPreview()
}
</script>

<template>
  <NeoDrawer
    v-model:open="open"
    :eyebrow="__('Order {0}', [order.name])"
    :title="__('Order ready', null, 'Store pickup')"
    :before-close="() => !isSaving"
  >
    <div v-if="!preview && !failure" class="space-y-5" aria-hidden="true">
      <Skeleton class="h-28 w-full rounded-lg" />
      <Skeleton class="h-40 w-full rounded-lg" />
    </div>
    <p v-else-if="!preview" class="neo-error" role="alert">{{ failure }}</p>

    <template v-else>
      <p class="neo-part !mt-0">{{ __('Set aside for {0}', [person], 'Store pickup') }}</p>
      <PickupLines :lines="lines" />

      <div class="flex flex-wrap items-baseline justify-between gap-x-3">
        <p class="neo-part">{{ __('The e-mail that leaves') }}</p>
        <span v-if="isTold" class="neo-help">{{ __('to {0}', [email.to], 'An e-mail') }}</span>
      </div>
      <p v-if="silence" class="neo-note m-0">{{ silence }}</p>
      <!-- The merchant's own template: what he wrote, as it is sent. -->
      <iframe
        v-else-if="email.html"
        class="block h-96 w-full rounded-5 border border-outline-gray-2 bg-white"
        sandbox=""
        :srcdoc="email.html"
        :title="__('The e-mail that leaves')"
      />
      <div v-else class="rounded-5 border border-outline-gray-2 bg-surface-elevation-1 px-4 py-3 text-base leading-relaxed text-ink-gray-8">
        <p class="m-0 font-semibold text-ink-gray-9">{{ email.heading }}</p>
        <p class="m-0 mt-1.5">{{ email.intro }}</p>
        <p v-if="note.trim()" class="m-0 mt-2 whitespace-pre-line break-words">{{ note.trim() }}</p>
        <dl v-if="email.week.length" class="m-0 mt-2 grid grid-cols-[auto_1fr] gap-x-4 text-sm">
          <template v-for="row in email.week" :key="row.days">
            <dt>{{ row.days }}</dt>
            <dd class="m-0">{{ row.text }}</dd>
          </template>
        </dl>
        <p v-for="closure in email.closures" :key="closure" class="m-0 text-sm">{{ closure }}</p>
        <p v-if="email.due" class="m-0 mt-2">{{ email.due }}</p>
      </div>

      <template v-if="isTold">
        <div class="flex items-baseline justify-between gap-3">
          <label class="neo-part" for="pickup-note">{{ __('A word to add') }}</label>
          <span class="neo-help">{{ __('Optional', null, 'A field') }}</span>
        </div>
        <Textarea id="pickup-note" v-model="note" :rows="2" :maxlength="NOTE_MAX" :disabled="isSaving" />
      </template>
    </template>

    <template #rail>
      <template v-if="preview">
        <p class="neo-eyebrow m-0">{{ __('It waits here', null, 'Store pickup') }}</p>
        <template v-if="place">
          <p class="neo-place m-0 mt-3">{{ place.title }}</p>
          <p class="m-0 mt-2 text-base leading-normal text-ink-gray-7">
            <span v-for="line in place.lines" :key="line" class="block">{{ line }}</span>
          </p>
          <dl class="m-0 mt-4">
            <div v-for="row in days" :key="row.day" class="flex justify-between gap-3 py-1 text-base text-ink-gray-7">
              <dt>{{ row.day }}</dt>
              <dd class="m-0 text-end tabular-nums">{{ row.text }}</dd>
            </div>
          </dl>
        </template>
        <p v-else class="neo-help m-0 mt-3">{{ __('This place is no longer in your stocks.') }}</p>
        <p class="neo-help m-0 mt-4">
          {{ units === 1 ? __('The item stays reserved until it is handed over.') : __('The {0} items stay reserved until they are handed over.', [count(units)]) }}
          {{ __('No shipping e-mail leaves.') }}
        </p>

        <div class="mt-auto pt-4">
          <p v-if="failure" class="neo-error mb-3" role="alert">{{ failure }}</p>
          <Button
            class="w-full !px-2 !text-base"
            variant="solid"
            theme="gray"
            size="lg"
            icon-left="lucide-package-check"
            :label="actionLabel"
            :loading="isSaving"
            :disabled="isShort"
            @click="confirm"
          />
        </div>
      </template>
    </template>
  </NeoDrawer>
</template>
