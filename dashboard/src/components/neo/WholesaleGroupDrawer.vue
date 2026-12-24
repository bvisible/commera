<!-- //// Neoffice — added file (no upstream equivalent).
     A group of the Wholesale page (board 07b): its prices and first order save as chosen; the rest is ticked elsewhere. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Select, Skeleton } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { count } from '../../data/format'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const NONE = 'none'
const TERMS = [0, 10, 14, 20, 30, 45, 60, 90]

const props = defineProps({
  group: { type: String, required: true },
  priceLists: { type: Array, default: () => [] },
  // The delay a group without its own takes, and the one of « On an invoice », which comes before every group's.
  companyTerms: { type: String, default: '' },
  invoiceTerms: { type: String, default: '' },
})

const emit = defineEmits(['saved', 'removed', 'go'])
const open = defineModel('open', { type: Boolean, required: true })

const router = useRouter()
const request = useAdminRead('wholesale.get_wholesale_group', { params: () => ({ group: props.group }), quiet: true })
const detail = ref(null)
// Kept apart so that a refused choice goes back to what the server holds.
const firstOrder = ref('')
const catalogues = ref(false)
watch(() => request.data, (data) => data && (detail.value = data))
watch(detail, (data) => {
  firstOrder.value = data.first_order
  catalogues.value = data.catalogues
})
watch(open, (isOpen) => isOpen && request.reload())

const saveGroup = useAdminAction('wholesale.save_wholesale_group')
const removeGroup = useAdminAction('wholesale.remove_wholesale_group')
const state = ref('')

// One write at a time: the call is shared, and a second one would abort the first.
let queue = Promise.resolve()
function save(values) {
  state.value = 'saving'
  queue = queue.then(async () => {
    try {
      const answer = await saveGroup.submit({ group: props.group, values: JSON.stringify(values) })
      if (answer) detail.value = answer
      state.value = answer ? 'saved' : ''
      if (answer) emit('saved')
    } catch {
      state.value = ''
      firstOrder.value = detail.value.first_order
      catalogues.value = detail.value.catalogues
    }
  })
}

const listOptions = computed(() => {
  const current = detail.value?.price_list
  const options = [{ label: __('None of its own'), value: NONE }, ...props.priceLists]
  if (current && !options.some((option) => option.value === current)) options.push({ label: current, value: current })
  return options
})
const termsLabel = (days) => (days ? __('{0} days net', [days]) : __('On receipt'))
// Terms that are not « one invoice, N days later » (instalments, end of month) have no number of days: they show by name.
const OWN_TERMS = -1
const COMPANY_TERMS = -2
const termsOptions = computed(() => {
  const { payment_days: days, payment_label: label } = detail.value
  const options = [...new Set([...TERMS, days ?? 0])].sort((a, b) => a - b).map((value) => ({ label: termsLabel(value), value }))
  if (days == null && label) options.unshift({ label, value: OWN_TERMS })
  return [{ label: props.companyTerms ? __("The company's: {0}", [props.companyTerms]) : __("The company's"), value: COMPANY_TERMS }, ...options]
})
const terms = computed(() => detail.value.payment_days ?? (detail.value.payment_label ? OWN_TERMS : COMPANY_TERMS))
function pickTerms(value) {
  if (Number(value) !== OWN_TERMS) save({ payment_days: Number(value) === COMPANY_TERMS ? null : Number(value) })
}

const FIRST_ORDER = [
  {
    value: 'transfer_first',
    title: __('Bank transfer first, then on an invoice'),
    text: __('By itself, once the first order is paid. An invoice already paid: on an invoice at once.'),
  },
  { value: 'invoice_now', title: __('On an invoice from the first one'), text: __('No order to pay in advance.') },
]

const CATALOGUES = [
  {
    value: true,
    title: __('They make their catalogues'),
    text: __('With their brand and their margins: PDF, Excel, CSV, Shopify, links and feeds.'),
  },
  { value: false, title: __('No catalogue'), text: __('They see their prices and order.') },
]

function scopeText(row) {
  const shops = (row.shops ?? []).join(', ')
  if (row.scope === 'group') return shops ? __('this group, in {0}', [shops]) : __('this group')
  if (row.scope === 'both_groups') return __('ticked for every group')
  if (row.scope === 'shops') return shops
  return __('for everyone')
}

// The methods open to everyone are said on one line, after the ones ticked for a group or a shop (design board 07b).
const paymentRows = computed(() => {
  const rows = detail.value.payments
  const open = rows.filter((row) => row.scope === 'everyone')
  const joined = open.length ? [{ name: open.map((row) => row.name).join(', '), scope: 'everyone' }] : []
  return [...rows.filter((row) => row.scope !== 'everyone'), ...joined]
})
const paymentCount = computed(() => detail.value.payments.length)
const summary = computed(() => [
  [__('Prices'), detail.value.price_list || __('None of its own')],
  [__('Payments'), paymentCount.value === 1 ? __('1 method') : __('{0} methods', [paymentCount.value])],
  [__('Deliveries'), String(detail.value.deliveries.length)],
  [__('1st order'), detail.value.first_order === 'transfer_first' ? __('bank transfer first') : __('on an invoice')],
  [__('Catalogues'), detail.value.catalogues ? __('yes') : __('no')],
])

function goTo(tab) {
  open.value = false
  emit('go', tab)
}

const customersLink = computed(() => ({
  path: '/customers',
  query: { filters: JSON.stringify([['customer_group', '=', props.group]]) },
}))

async function remove() {
  const confirmed = await askConfirm({
    title: __('Take {0} off this page?', [props.group]),
    message: __('The group, its customers and its prices stay as they are. Only this page stops listing it.'),
    confirmLabel: __('Take off'),
    cancelLabel: __('Cancel'),
  })
  if (!confirmed) return
  try {
    const answer = await removeGroup.submit({ group: props.group })
    if (!answer) return
    open.value = false
    emit('removed', answer)
  } catch {
    // useAdminAction has already said why.
  }
}
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Customer group')" :title="group">
    <p v-if="request.error && !detail" class="neo-note">
      {{ __('These could not be loaded.') }}
      <Button :label="__('Try again')" variant="ghost" @click="request.reload()" />
    </p>
    <div v-else-if="!detail" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 4" :key="row" class="h-14 w-full rounded-lg" />
    </div>

    <template v-else>
      <p class="neo-eyebrow neo-section !mt-0"><span class="neo-num">1</span>{{ __('Prices') }}</p>
      <div class="neo-field-grid">
        <div class="min-w-0">
          <label class="neo-help mb-1 block">{{ __("The group's price list") }}</label>
          <Select
            class="w-full"
            :options="listOptions"
            :model-value="detail.price_list || NONE"
            @update:model-value="save({ price_list: $event === NONE ? null : $event })"
          />
          <p class="neo-help mt-1">{{ __("A list set on a customer's page comes first.") }}</p>
        </div>
        <div class="min-w-0">
          <label class="neo-help mb-1 block">{{ __('Time to pay an invoice') }}</label>
          <Select
            class="w-full"
            :options="termsOptions"
            :model-value="terms"
            @update:model-value="pickTerms"
          />
          <p v-if="invoiceTerms" class="neo-help mt-1">
            {{ __('Paying on an invoice has its own delay, {0}: it comes before this one.', [invoiceTerms]) }}
          </p>
        </div>
      </div>

      <p class="neo-eyebrow neo-section"><span class="neo-num">2</span>{{ __('Payments') }}</p>
      <template v-for="row in paymentRows" :key="row.name">
        <div v-if="row.scope === 'business_only'" class="neo-frame my-1">
          <p class="m-0 flex flex-wrap items-center gap-2">
            <span class="lucide-check size-4 shrink-0 text-ink-green-7" aria-hidden="true" />
            <strong>{{ row.name }}</strong>
            <span class="neo-pill neo-pill--ink">{{ __('B2B only') }}</span>
          </p>
          <div class="my-2 flex flex-wrap items-center gap-2">
            <span class="neo-frame__label">{{ __('In:') }}</span>
            <span v-if="!row.shops?.length">{{ __('All shops') }}</span>
            <span v-for="shop in row.shops" :key="shop" class="neo-tag">{{ shop }}</span>
            <span class="neo-frame__label sm:ms-3">{{ __('For:') }}</span>
            <span v-if="!row.groups?.length">{{ __('Resellers') }}</span>
            <span v-for="name in row.groups" :key="name" class="neo-tag">{{ name }}</span>
          </div>
          <strong class="text-sm">{{ __('Never offered to the public, even when nothing is ticked.') }}</strong>
        </div>
        <div v-else class="neo-row">
          <span class="lucide-check size-4 shrink-0 text-ink-green-7" aria-hidden="true" />
          <strong class="min-w-0 flex-1">{{ row.name }}</strong>
          <span class="neo-line__meta">{{ scopeText(row) }}</span>
        </div>
      </template>
      <button type="button" class="neo-textlink mt-2" @click="goTo('payments')">{{ __('Tick in Payments') }} →</button>

      <p class="neo-eyebrow neo-section"><span class="neo-num">3</span>{{ __('Deliveries') }}</p>
      <div v-for="row in detail.deliveries" :key="row.name" class="neo-row">
        <span class="lucide-check size-4 shrink-0 text-ink-green-7" aria-hidden="true" />
        <strong class="min-w-0 flex-1">{{ row.name }}</strong>
        <span class="neo-line__meta">{{ scopeText(row) }}</span>
      </div>
      <button type="button" class="neo-textlink mt-2" @click="goTo('shipping')">{{ __('Tick in Delivery') }} →</button>

      <p id="first-order" class="neo-eyebrow neo-section"><span class="neo-num">4</span>{{ __('First order') }}</p>
      <div class="neo-choices" role="radiogroup" aria-labelledby="first-order">
        <label v-for="choice in FIRST_ORDER" :key="choice.value" class="neo-choice">
          <input
            type="radio"
            name="first-order"
            v-model="firstOrder"
            :value="choice.value"
            @change="save({ first_order: choice.value })"
          />
          <span class="min-w-0">
            <span class="neo-line__name block">{{ choice.title }}</span>
            <span class="neo-line__meta block">{{ choice.text }}</span>
          </span>
        </label>
      </div>

      <p id="group-catalogues" class="neo-eyebrow neo-section"><span class="neo-num">5</span>{{ __('Catalogues') }}</p>
      <div class="neo-choices" role="radiogroup" aria-labelledby="group-catalogues">
        <label v-for="choice in CATALOGUES" :key="choice.title" class="neo-choice">
          <input
            type="radio"
            name="group-catalogues"
            v-model="catalogues"
            :value="choice.value"
            @change="save({ catalogues: choice.value ? 1 : 0 })"
          />
          <span class="min-w-0">
            <span class="neo-line__name block">{{ choice.title }}</span>
            <span class="neo-line__meta block">{{ choice.text }}</span>
          </span>
        </label>
      </div>
      <p class="neo-help mt-2">{{ __('One customer is cut off on their own page.') }}</p>
    </template>

    <template v-if="detail" #foot>
      <Button variant="ghost" theme="gray" :label="__('Take this group off the page')" :loading="removeGroup.loading" @click="remove" />
    </template>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('This group') }}</p>
      <p class="neo-rail__title">{{ group }}</p>
      <template v-if="detail">
        <p class="neo-line__meta m-0 mb-2">
          {{ detail.customers === 1 ? __('1 customer') : __('{0} customers', [count(detail.customers)]) }}
        </p>
        <dl class="m-0">
          <div v-for="[label, value] in summary" :key="label" class="neo-row items-start justify-between">
            <dt class="text-ink-gray-6">{{ label }}</dt>
            <dd class="m-0 min-w-0 text-end text-base-medium text-ink-gray-9">{{ value }}</dd>
          </div>
        </dl>
      </template>
      <div class="mt-auto flex flex-col gap-3 pt-4">
        <p v-if="state" class="m-0" aria-live="polite">
          <span class="neo-pill" :class="state === 'saved' ? 'neo-pill--success' : 'neo-pill--muted'">
            {{ state === 'saved' ? __('Saved') : __('Saving…') }}
          </span>
        </p>
        <Button variant="outline" size="md" icon-left="lucide-users" :label="__('See its customers')" @click="router.push(customersLink)" />
      </div>
    </template>
  </NeoDrawer>
</template>
