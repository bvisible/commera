<!-- //// Neoffice — added file (no upstream equivalent). The buyer is at the counter: the goods leave with them, and what is
     left to pay is taken in the same gesture, through the till that is open (orders/till.py). Without `pkg`, a payment alone. -->
<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { Button, Select, Skeleton, TabButtons, TextInput } from 'frappe-ui'
import CashTender from '../neo/CashTender.vue'
import NeoDrawer from '../neo/NeoDrawer.vue'
import TillPicks from '../neo/TillPicks.vue'
import EarlyDiscountChoice from './EarlyDiscountChoice.vue'
import PickupLines from './PickupLines.vue'
import { readAmount, toCents, writeAmount } from '../neo/cashTender'
import { createAdminCaller } from '../../data/adminCaller'
import { newRequestKey, wasAborted } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { bareMoney, fullMoney } from '../../data/format'
import { __ } from '../../data/translation'
import { leftAfter } from './earlyDiscount'
import { whenTime } from './fulfilmentView'
import { AT_THE_COUNTER, CASH, LATER, TRANSFER, keepSession, methodOptions, noTillText, planPayment, tillParams } from './pickupView'

const props = defineProps({
  order: { type: Object, required: true },
  pkg: { type: Object, default: null },
  itemsByDetail: { type: Object, required: true },
})
const emit = defineEmits(['done', 'stale'])
const open = defineModel('open', { type: Boolean, required: true })

const { attempt } = createAdminCaller('')
const counter = ref(null)
// What the window opened on: the page behind it is read again after a refusal, and may have nothing to hand over any more.
const held = shallowRef(null)
const method = ref(CASH)
const session = ref('')
// The till chosen was closed since: the merchant chooses again, even when a single one is left.
const isTillAsked = ref(false)
const modeOfPayment = ref('')
const typedAmount = ref('')
const received = ref(0)
const failure = ref('')
const isSaving = ref(false)
let requestKey = ''

watch(
  open,
  async (isShown) => {
    counter.value = null
    failure.value = typedAmount.value = session.value = ''
    isTillAsked.value = false
    if (!isShown) return
    held.value = props.pkg
    // One key for the whole opening: an answer lost on the way is asked again, never booked twice.
    requestKey = newRequestKey()
    // Goods bought on account, or paid by a transfer on its way, leave without money unless the merchant says otherwise.
    method.value = props.pkg && !props.order.pickup.pays_there ? LATER : CASH
    await readCounter()
  },
  { immediate: true },
)

async function readCounter() {
  const { data, error } = await attempt(
    'neo_pickup.get_counter',
    { sales_order: props.order.name, delivery_note: held.value?.id },
    { quiet: true },
  )
  if (wasAborted(error)) return
  if (!data) {
    failure.value ||= errorMessage(error)
    return
  }
  counter.value = data
  const kept = keepSession(data.tills?.sessions, session.value, isTillAsked.value)
  if (session.value && !kept) {
    isTillAsked.value = true
    // Any other refusal keeps its own words when no till was to count this money.
    if (failure.value && pays.value && isAtTheCounter.value)
      failure.value = __('This till was closed meanwhile: nothing was written. Look where this money goes, then confirm again.')
  }
  session.value = kept
  // After a refusal, what was typed stays as long as the order still asks for that much.
  const typed = readAmount(typedAmount.value)
  if (!typed || typed > toCents(data.due)) typedAmount.value = writeAmount(toCents(data.to_collect))
}

const money = (cents) => fullMoney(cents / 100, counter.value?.currency)
const dueCents = computed(() => toCents(counter.value?.due))
const asksMoney = computed(() => Boolean(counter.value?.can_collect && counter.value.to_collect > 0))
// The goods say what is asked with them; a payment alone may be a part of what is left.
const amount = computed(() => (held.value ? toCents(counter.value?.to_collect) : readAmount(typedAmount.value)))
const amountProblem = computed(() => {
  if (held.value || !asksMoney.value) return ''
  if (!amount.value) return __('Enter an amount.')
  return amount.value > dueCents.value ? __('{0} at most.', [money(dueCents.value)]) : ''
})

const methods = computed(() =>
  methodOptions([
    held.value
      ? { value: LATER, label: __('Not yet', null, 'A payment') }
      : { value: TRANSFER, label: __('Transfer', null, 'A payment') },
  ]),
)
const methodLabel = computed(() => methods.value.find((entry) => entry.value === method.value)?.label ?? '')
const isAtTheCounter = computed(() => AT_THE_COUNTER.includes(method.value))
const pays = computed(() => asksMoney.value && method.value !== LATER)

const sessions = computed(() => counter.value?.tills?.sessions ?? [])
const till = computed(() => sessions.value.find((entry) => entry.name === session.value) ?? null)
const plan = computed(() => planPayment(counter.value?.tills, { method: method.value, session: session.value }))
watch(plan, (next) => {
  if (!next.modes.includes(modeOfPayment.value)) modeOfPayment.value = next.modes[0] ?? ''
})

const tillText = computed(() => {
  if (!pays.value || !isAtTheCounter.value) return ''
  return {
    '': till.value ? __('Till {0}, open since {1}.', [till.value.till, whenTime(till.value.opened_at)], 'A till') : '',
    choose: __('Choose the till this money goes in.'),
    lacks: __('The till {0} does not take this method: this amount will not be in its day.', [till.value?.till]),
    none: noTillText(),
    others: noTillText(counter.value.tills?.others),
  }[plan.value.gap]
})

const canConfirm = computed(() => {
  if (!counter.value) return false
  if (!pays.value) return Boolean(held.value)
  if (amountProblem.value) return false
  if (!isAtTheCounter.value) return true
  if (plan.value.gap === 'choose' || !plan.value.modes.length) return false
  return method.value !== CASH || received.value >= amount.value
})

const actionLabel = computed(() => {
  if (!held.value) return __('Collect {0}', [money(amount.value)], 'Store pickup')
  return pays.value ? __('Collect and hand over', null, 'Store pickup') : __('Hand over to the customer', null, 'Store pickup')
})

const lines = computed(() =>
  (held.value?.lines ?? []).map((line, index) => ({
    key: line.dn_detail || line.so_detail || index,
    item: props.itemsByDetail[line.so_detail] ?? { title: line.item_code },
    qty: line.qty,
    note: line.item_code,
  })),
)
const person = computed(() => props.order.pickup.person || props.order.customer)
const facts = computed(() => {
  if (!counter.value) return []
  const total = toCents(counter.value.total)
  const rows = [
    [__('Order total'), total],
    [__('Already paid'), total - dueCents.value],
  ]
  const left = pays.value ? toCents(leftAfter(props.order, amount.value / 100, dueCents.value / 100)) : dueCents.value
  if (left > 0 && (held.value || pays.value)) rows.push([__('Left to pay after this', null, 'Store pickup'), left])
  return rows.map(([label, cents]) => ({ label, value: bareMoney(cents / 100) }))
})

async function confirm() {
  if (isSaving.value || !canConfirm.value) return
  isSaving.value = true
  failure.value = ''
  const taken = pays.value ? amount.value : 0
  const { data, error } = await attempt(
    held.value ? 'neo_pickup.hand_over_pickup' : 'fulfilment.record_payment',
    {
      sales_order: props.order.name,
      ...(held.value ? { delivery_note: held.value.id } : {}),
      ...(pays.value
        ? {
            method: method.value,
            amount: taken / 100,
            expected_due: counter.value.due,
            ...(isAtTheCounter.value ? tillParams(counter.value.tills, plan.value, modeOfPayment.value) : {}),
          }
        : {}),
      request_key: requestKey,
    },
    { quiet: true },
  )
  isSaving.value = false
  if (data) {
    emit('done', { collected: taken / 100, handedOver: Boolean(held.value) })
    return
  }
  if (wasAborted(error)) return
  failure.value = errorMessage(error)
  // The refusal may say that a till was closed or that the order was paid since: what is shown is read again, here and on the page.
  emit('stale')
  await readCounter()
}
</script>

<template>
  <NeoDrawer
    v-model:open="open"
    :eyebrow="
      held ? __('Order {0} · ready since {1}', [order.name, whenTime(held.created_at)], 'Store pickup') : __('Order {0}', [order.name])
    "
    :title="held ? __('Hand over to the customer', null, 'Store pickup') : __('Collect the payment', null, 'Store pickup')"
    :before-close="() => !isSaving"
  >
    <div v-if="!counter && !failure" class="space-y-5" aria-hidden="true">
      <Skeleton class="h-28 w-full rounded-lg" />
      <Skeleton class="h-60 w-full rounded-lg" />
    </div>
    <p v-else-if="!counter" class="neo-error" role="alert">{{ failure }}</p>

    <template v-else>
      <template v-if="held">
        <p class="neo-part !mt-0">{{ __('Handed to {0}', [person], 'Store pickup') }}</p>
        <PickupLines :lines="lines" />
      </template>

      <template v-if="asksMoney">
        <template v-if="!held">
          <EarlyDiscountChoice v-model="typedAmount" :order="order" :disabled="isSaving" class="mb-4" />
          <label class="neo-part !mt-0" for="pickup-amount">{{ __('Amount to collect') }}</label>
          <TextInput
            id="pickup-amount"
            v-model="typedAmount"
            class="w-full"
            type="text"
            inputmode="decimal"
            autocomplete="off"
            :disabled="isSaving"
            :aria-invalid="Boolean(amountProblem)"
          >
            <template #suffix><span aria-hidden="true">{{ counter.currency }}</span></template>
          </TextInput>
          <p v-if="amountProblem" class="neo-error" role="alert">{{ amountProblem }}</p>
        </template>

        <p class="neo-part">{{ __('Payment') }}</p>
        <TabButtons v-model="method" :options="methods" fluid :disabled="isSaving" :aria-label="__('Payment')" />

        <template v-if="pays && isAtTheCounter">
          <template v-if="sessions.length > 1 || (isTillAsked && sessions.length)">
            <p class="neo-part">{{ __('Till', null, 'A till') }}</p>
            <TillPicks v-model:session="session" :sessions="sessions" :label="__('Till', null, 'A till')" :disabled="isSaving" />
          </template>

          <Select
            v-if="plan.modes.length > 1"
            v-model="modeOfPayment"
            class="mt-4"
            :label="__('Recorded as', null, 'A payment')"
            :options="plan.modes.map((mode) => ({ label: __(mode), value: mode }))"
            :disabled="isSaving"
          />
          <p v-if="!plan.modes.length && plan.gap !== 'choose'" class="neo-error" role="alert">
            {{ __('Your books have no mode of payment for « {0} ». Add one, or choose another way to pay.', [methodLabel]) }}
          </p>

          <CashTender
            v-if="method === CASH"
            v-model:received="received"
            class="mt-5"
            :due="amount"
            :currency="counter.currency"
            :disabled="isSaving"
            @enter="confirm"
          />
          <p v-else class="neo-note m-0 mt-4">
            <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
            {{ __('Take the payment on your terminal first: this only writes it down.') }}
          </p>
        </template>
      </template>
    </template>

    <template #rail>
      <template v-if="counter">
        <template v-if="counter.due > 0">
          <p class="neo-eyebrow m-0">{{ __('To collect') }}</p>
          <p class="neo-due m-0 mt-2">{{ money(asksMoney ? amount : dueCents) }}</p>
        </template>
        <p v-else class="neo-eyebrow m-0">{{ __('Paid') }}</p>
        <dl class="m-0 mt-4">
          <div v-for="row in facts" :key="row.label" class="flex justify-between gap-3 py-1 text-base text-ink-gray-7">
            <dt>{{ row.label }}</dt>
            <dd class="m-0 tabular-nums">{{ row.value }}</dd>
          </div>
        </dl>
        <p v-if="counter.due > 0 && !counter.can_collect" class="neo-note m-0 mt-4">
          {{ __('Your account cannot record a payment: hand the order over, someone else records what is paid.') }}
        </p>
        <p v-if="held" class="neo-help m-0 mt-4">
          {{ __('The goods leave the stock of the pickup place. No delivery e-mail leaves.') }}
        </p>

        <div class="mt-auto pt-4">
          <p v-if="tillText" class="neo-note m-0 mb-3" :class="{ 'neo-note--warn': plan.gap }" aria-live="polite">
            <span class="mt-0.5 size-4 shrink-0" :class="plan.gap ? 'lucide-triangle-alert' : 'lucide-calculator'" aria-hidden="true" />
            <span class="min-w-0">{{ tillText }}</span>
          </p>
          <p v-if="failure" class="neo-error mb-3" role="alert">{{ failure }}</p>
          <Button
            class="w-full !px-2 !text-base"
            variant="solid"
            theme="gray"
            size="lg"
            icon-left="lucide-hand-coins"
            :label="actionLabel"
            :loading="isSaving"
            :disabled="!canConfirm"
            @click="confirm"
          />
        </div>
      </template>
    </template>
  </NeoDrawer>
</template>
