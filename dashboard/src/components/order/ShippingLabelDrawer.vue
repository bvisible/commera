<!-- //// Neoffice — added file (no upstream equivalent).
     The Swiss Post label of a parcel being packed (design boards e1, e1b): a parcel label or a WebStamp stamp, its price, and
     beside it what will be printed. Making the label ships nothing: the parcel leaves by its own button. Another carrier keeps
     upstream's own window (LabelDialog.vue). -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { watchDebounced } from '@vueuse/core'
import { Button, Skeleton, TabButtons, TextInput } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import { createAdminCaller } from '../../data/adminCaller'
import { newRequestKey, wasAborted } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { bareMoney, fullMoney } from '../../data/format'
import { __ } from '../../data/translation'
import { usePageQuery } from '../../utils/pageWidth'
import {
  OTHER,
  PARCEL,
  STAMP,
  firstService,
  keepAllowed,
  priceLines,
  readKilos,
  shownStamps,
  sumOf,
  tierOf,
} from './shippingLabel'

const props = defineProps({
  order: { type: Object, required: true },
  pkg: { type: Object, default: null },
})

const emit = defineEmits(['other', 'made', 'unanswered'])
const open = defineModel('open', { type: Boolean, required: true })

const { attempt } = createAdminCaller('swiss_post.')
const quiet = { quiet: true }

const choices = ref(null)
const catalogue = ref(null)
const preview = ref(null)
const kind = ref(PARCEL)
const form = reactive({ weight: '', service: '', stamp: '', size: 'A6', options: [], instructions: [] })
const showsAllServices = ref(false)
const showsAllStamps = ref(false)
const showsInstructions = ref(false)
const failure = ref('')
const isMaking = ref(false)
// Swiss Post never answered for a stamp that may be charged: this window orders nothing more.
const isUncertain = ref(false)
let requestKey = ''

const packageCall = () => ({ sales_order: props.order.name, delivery_note: props.pkg.id })
const money = (amount) => fullMoney(amount, choices.value?.currency)

watch(
  () => open.value && props.pkg?.id,
  async (isShown) => {
    choices.value = catalogue.value = preview.value = null
    failure.value = ''
    isUncertain.value = showsAllServices.value = showsAllStamps.value = showsInstructions.value = false
    if (!isShown) return
    requestKey = newRequestKey()
    const { data, error } = await attempt('get_label_choices', packageCall(), quiet)
    if (wasAborted(error)) return
    if (!data) {
      failure.value = errorMessage(error)
      return
    }
    choices.value = data
    kind.value = data.kinds[0]
    const service = firstService(data.services)
    Object.assign(form, { weight: String(data.weight), service: service?.code ?? '', stamp: '', size: data.size, options: [], instructions: [] })
    if (service) Object.assign(form, keepAllowed(service, form))
  },
  { immediate: true },
)

const kilos = computed(() => readKilos(form.weight))
const isPhone = usePageQuery('(max-width: 639px)')
const kinds = computed(() =>
  [
    { value: PARCEL, label: __('Swiss Post parcel'), short: __('Parcel') },
    { value: STAMP, label: __('WebStamp stamp'), short: __('Stamp') },
    { value: OTHER, label: __('Another carrier'), short: __('Other', null, 'Another carrier') },
  ]
    .filter(({ value }) => value === OTHER || choices.value?.kinds.includes(value))
    .map(({ value, label, short }) => ({ value, label: isPhone.value ? short : label })),
)
function chooseKind(value) {
  failure.value = ''
  if (value === OTHER) emit('other', props.pkg.id)
  else kind.value = value
}

// -- a parcel --
const services = computed(() => choices.value?.services ?? [])
const service = computed(() => services.value.find((entry) => entry.code === form.service) ?? null)
const shownServices = computed(() =>
  services.value.filter((entry) => entry.main || showsAllServices.value || entry.code === form.service || entry.chosen_by_buyer),
)
const priceOf = (entry) => tierOf(entry, kilos.value)?.price
const instructionsSaid = computed(
  () =>
    service.value?.instructions
      .filter((entry) => form.instructions.includes(entry.code))
      .map((entry) => entry.label)
      .join(', ') || __('None', null, 'No delivery instruction'),
)
watch(service, (entry) => entry && Object.assign(form, keepAllowed(entry, form)))

// -- a stamp --
const stamps = computed(() =>
  catalogue.value ? shownStamps(catalogue.value, kilos.value, showsAllStamps.value, form.stamp) : [],
)
const stamp = computed(() => catalogue.value?.stamps.find((entry) => entry.code === form.stamp) ?? null)
const stampFits = computed(() => Boolean(stamp.value) && kilos.value <= stamp.value.up_to)

async function readStamps(weight) {
  const { data, error } = await attempt('get_stamp_choices', { ...packageCall(), weight }, quiet)
  if (data) catalogue.value = data
  return { data, error }
}

watchDebounced(
  () => [kind.value === STAMP && Boolean(choices.value), kilos.value],
  async ([isShown, weight]) => {
    if (!isShown || !weight) return
    const { data, error } = await readStamps(weight)
    if (wasAborted(error)) return
    failure.value = data ? '' : errorMessage(error)
    if (data && !stampFits.value) form.stamp = data.suggested[0] ?? ''
  },
  { debounce: 300 },
)

watchDebounced(
  () => (open.value && kind.value === STAMP ? form.stamp : ''),
  async (code) => {
    preview.value = null
    if (!code) return
    const { data, error } = await attempt('preview_stamp', { ...packageCall(), service: code }, quiet)
    // The stamp can be ordered without its picture: a refusal is said and blocks nothing.
    if (!wasAborted(error) && code === form.stamp) preview.value = data ?? { problem: errorMessage(error) }
  },
  { debounce: 300 },
)

// -- the price and the label --
const lines = computed(() => {
  if (kind.value === STAMP) return stampFits.value ? [{ code: stamp.value.code, title: stamp.value.name, amount: stamp.value.price }] : null
  return service.value ? priceLines(service.value, kilos.value, form.options) : null
})
const price = computed(() => (lines.value ? sumOf(lines.value) : null))
const hasOwnPrice = computed(() => {
  const tier = tierOf(service.value, kilos.value)
  return Boolean(tier) && tier.price !== tier.public
})
const lineTitle = (line) => (line.up_to ? __('{0}, up to {1} kg', [line.title, line.up_to]) : line.title)

const weightProblem = computed(() => {
  if (!choices.value) return ''
  if (!kilos.value) return __('Enter the weight of the parcel.')
  if (kind.value === PARCEL && !lines.value) return __('Swiss Post carries parcels up to {0} kg.', [choices.value.heaviest])
  if (kind.value === STAMP && catalogue.value && !stamps.value.length) return __('No stamp carries this weight. Send it as a parcel.')
  return ''
})
const weightHint = computed(() => {
  if (!choices.value || kilos.value !== choices.value.weight) return ''
  return choices.value.weight_is_known
    ? __('Taken from the weight of the products')
    : __('Some products have no weight: weigh the parcel.')
})
const actionLabel = computed(() => {
  const words = kind.value === STAMP ? __('Order the stamp') : __('Make the label')
  return price.value == null ? words : `${words} · ${money(price.value)}`
})
const canMake = computed(() => price.value != null && kilos.value > 0 && !isUncertain.value)

async function make() {
  if (!canMake.value || isMaking.value) return
  isMaking.value = true
  failure.value = ''
  const isStamp = kind.value === STAMP
  const { data, error } = await attempt(
    'make_label',
    {
      ...packageCall(),
      service: isStamp ? form.stamp : form.service,
      weight: kilos.value,
      price: price.value,
      ...(isStamp
        ? {}
        : { size: form.size, options: JSON.stringify(form.options), instructions: JSON.stringify(form.instructions) }),
      request_key: requestKey,
    },
    quiet,
  )
  isMaking.value = false
  if (data) {
    emit('made', data)
    return
  }
  failure.value = errorMessage(error)
  isUncertain.value = error?.type === 'StampUncertainError'
  // What was refused was undone whole: the next try is another request.
  requestKey = newRequestKey()
  if (isUncertain.value) emit('unanswered')
  else await readPricesAgain(isStamp)
}

// The refusal may say that a price changed: the button asks the new one, never the old one again.
async function readPricesAgain(isStamp) {
  if (isStamp) {
    await readStamps(kilos.value)
    return
  }
  const { data } = await attempt('get_label_choices', packageCall(), quiet)
  if (data && choices.value) choices.value.services = data.services
}
</script>

<template>
  <NeoDrawer
    v-model:open="open"
    :eyebrow="pkg ? __('Order {0} · Package {1}', [order.name, pkg.no]) : ''"
    :title="__('Shipping label')"
    :before-close="() => !isMaking"
  >
    <div v-if="!choices && !failure" class="space-y-5" aria-hidden="true">
      <Skeleton class="h-10 w-full rounded-lg" />
      <Skeleton class="h-40 w-full rounded-lg" />
    </div>
    <p v-else-if="!choices" class="neo-error" role="alert">{{ failure }}</p>

    <template v-else>
      <p class="neo-part !mt-0">{{ __('How does it leave?') }}</p>
      <TabButtons :model-value="kind" :options="kinds" fluid :aria-label="__('How does it leave?')" @update:model-value="chooseKind" />

      <template v-if="kind === PARCEL">
        <p id="label-service" class="neo-part">{{ __('Service', null, 'A postal service') }}</p>
        <div class="neo-picks" role="radiogroup" aria-labelledby="label-service">
          <label v-for="entry in shownServices" :key="entry.code" class="neo-pick">
            <input v-model="form.service" type="radio" name="label-service" :value="entry.code" />
            <span class="min-w-0 flex-1">
              <span class="neo-pick__name">
                {{ entry.title }}
                <span v-if="entry.chosen_by_buyer" class="neo-pill neo-pill--muted">{{ __('Chosen by the buyer') }}</span>
              </span>
              <span class="neo-line__meta block">{{ entry.blurb }}</span>
            </span>
            <span class="neo-pick__price">{{ priceOf(entry) == null ? '—' : money(priceOf(entry)) }}</span>
          </label>
          <button v-if="!showsAllServices" type="button" class="neo-pick" aria-expanded="false" @click="showsAllServices = true">
            <span class="min-w-0 flex-1 text-start">{{ __('Bulky goods, Swiss-Express') }}</span>
            <span class="lucide-chevron-down size-4 text-ink-gray-5" aria-hidden="true" />
          </button>
        </div>
      </template>

      <template v-else>
        <div v-if="stamps.length || !catalogue" class="flex items-baseline justify-between gap-3">
          <p id="label-stamp" class="neo-part">{{ __('Stamp') }}</p>
          <span class="neo-help">{{ __("Swiss Post's catalogue") }}</span>
        </div>
        <Skeleton v-if="!catalogue && !failure && kilos" class="h-40 w-full rounded-lg" />
        <div v-else-if="stamps.length" class="neo-picks" role="radiogroup" aria-labelledby="label-stamp">
          <label v-for="entry in stamps" :key="entry.code" class="neo-pick">
            <input v-model="form.stamp" type="radio" name="label-stamp" :value="entry.code" />
            <span class="min-w-0 flex-1">
              <span class="neo-pick__name">{{ entry.name }}</span>
              <span class="neo-line__meta block">{{ entry.tracked ? __('With a tracking number') : __('Without tracking') }}</span>
            </span>
            <span class="neo-pick__price">{{ money(entry.price) }}</span>
          </label>
          <button v-if="!showsAllStamps" type="button" class="neo-pick" aria-expanded="false" @click="showsAllStamps = true">
            <span class="min-w-0 flex-1 text-start">{{ __('Every stamp of the catalogue') }}</span>
            <span class="lucide-chevron-down size-4 text-ink-gray-5" aria-hidden="true" />
          </button>
        </div>
      </template>

      <div class="neo-label-fields">
        <div>
          <label class="neo-part" for="label-weight">{{ __('Weight of the parcel') }}</label>
          <TextInput
            id="label-weight"
            v-model="form.weight"
            class="w-full"
            type="text"
            inputmode="decimal"
            autocomplete="off"
            :aria-invalid="Boolean(weightProblem)"
            aria-describedby="label-weight-hint"
          >
            <template #suffix><span aria-hidden="true">kg</span></template>
          </TextInput>
          <p id="label-weight-hint" :class="weightProblem ? 'neo-error' : 'neo-help mt-1.5'">{{ weightProblem || weightHint }}</p>
        </div>
        <div v-if="kind === PARCEL && service">
          <p class="neo-part">{{ __('Label size') }}</p>
          <TabButtons
            v-model="form.size"
            :options="service.sizes.map((value) => ({ label: value, value }))"
            fluid
            :aria-label="__('Label size')"
          />
        </div>
      </div>

      <template v-if="kind === PARCEL && service">
        <template v-if="service.options.length">
          <p class="neo-part">{{ __('In addition') }}</p>
          <div class="flex flex-wrap gap-2">
            <label v-for="option in service.options" :key="option.code" class="neo-extra">
              <input v-model="form.options" type="checkbox" :value="option.code" />
              {{ option.label }}
              <span class="neo-extra__price">+ {{ bareMoney(option.price) }}</span>
            </label>
          </div>
        </template>

        <div v-if="service.instructions.length" class="mt-5 border-t border-outline-gray-1">
          <button type="button" class="neo-fold" :aria-expanded="showsInstructions" @click="showsInstructions = !showsInstructions">
            <span class="neo-fold__name">{{ __('Delivery instructions') }}</span>
            <span class="min-w-0 truncate text-ink-gray-5">{{ instructionsSaid }}</span>
            <span class="lucide-chevron-down size-4 shrink-0 text-ink-gray-5 transition-transform" :class="{ 'rotate-180': showsInstructions }" aria-hidden="true" />
          </button>
          <div v-if="showsInstructions">
            <label v-for="entry in service.instructions" :key="entry.code" class="neo-check">
              <input v-model="form.instructions" type="checkbox" :value="entry.code" />
              {{ entry.label }}
            </label>
          </div>
        </div>
      </template>
    </template>

    <template #rail>
      <template v-if="choices">
        <p class="neo-eyebrow m-0">{{ kind === STAMP ? __('Preview of the stamp') : __('Preview · {0}', [form.size]) }}</p>

        <!-- A picture of what will be printed: the code and the number come from Swiss Post. -->
        <div v-if="kind === PARCEL" class="neo-parcel mt-8">
          <div class="neo-parcel__from">
            <p class="m-0"><span v-for="line in choices.sender" :key="line" class="block">{{ line }}</span></p>
            <strong>{{ service?.mark }}</strong>
          </div>
          <p class="neo-parcel__to"><span v-for="line in choices.recipient" :key="line" class="block">{{ line }}</span></p>
          <div class="neo-parcel__code">
            <span class="neo-parcel__bars" aria-hidden="true" />
            <p class="m-0">{{ __('Bar code and number given by Swiss Post') }}</p>
          </div>
        </div>
        <p v-else-if="preview?.problem" class="neo-help mt-8">{{ preview.problem }}</p>
        <img v-else-if="preview" class="neo-parcel mt-8 w-full p-2" :src="preview.image" :alt="__('Preview of the stamp')" />
        <Skeleton v-else-if="form.stamp" class="mt-8 h-40 w-full rounded-lg" />

        <template v-if="lines">
          <dl class="m-0 mt-4">
            <div v-for="line in lines" :key="line.code" class="flex justify-between gap-3 py-1 text-base text-ink-gray-7">
              <dt>{{ lineTitle(line) }}</dt>
              <dd class="m-0 tabular-nums">{{ bareMoney(line.amount) }}</dd>
            </div>
          </dl>
          <p class="neo-sum">
            <span>{{ kind === STAMP ? __('Charged by WebStamp') : __('To pay to Swiss Post') }}</span>
            <strong>{{ money(price) }}</strong>
          </p>
          <p class="neo-help m-0 mt-3">
            <template v-if="kind === STAMP">
              {{ __('The preview is free. The price comes from Swiss Post. The stamp already carries the address.') }}
              <template v-if="!catalogue?.for_real">{{ __('Test account: this stamp cannot be posted.') }}</template>
            </template>
            <template v-else>
              {{
                hasOwnPrice
                  ? __("Your own price, VAT included. Swiss Post's invoice prevails.")
                  : __("Public price, VAT included. Swiss Post's invoice prevails.")
              }}
              <template v-if="order.shipping">{{ __('The buyer paid {0} for the delivery.', [fullMoney(order.shipping, order.currency)]) }}</template>
            </template>
          </p>
        </template>

        <div class="mt-auto pt-4">
          <p v-if="failure" class="neo-error mb-3" role="alert">{{ failure }}</p>
          <Button
            class="w-full !px-2 !text-base"
            variant="solid"
            theme="gray"
            size="lg"
            icon-left="lucide-printer"
            :label="actionLabel"
            :loading="isMaking"
            :disabled="!canMake"
            @click="make"
          />
        </div>
      </template>
    </template>
  </NeoDrawer>
</template>
