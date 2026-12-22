<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Wholesale (board 07). Payments and deliveries are only read here: they are ticked on their own pages. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Dropdown, Select, Skeleton, Switch, Textarea, toast } from 'frappe-ui'
import B2BSettings from './B2BSettings.vue'
import NeoSettingsPane from '../neo/NeoSettingsPane.vue'
import WholesaleGroupDrawer from '../neo/WholesaleGroupDrawer.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { b2bEnabled, b2bQuotesEnabled } from '../../data/boot'
import { count, longDate } from '../../data/format'
import { loadAllRules, methodRules } from '../../data/methodRules'
import { __ } from '../../data/translation'
import { useSettingsTab } from '../../data/useSettingsTab'
import { customerRoute } from '../../ia/routes'
import { settings } from '../../ia/settings'

const ACCOUNT = 'on_account'

const props = defineProps({ active: { type: Boolean, default: false } })

const router = useRouter()
const request = useAdminRead('wholesale.get_wholesale', { quiet: true })
const page = ref(null)
watch(() => request.data, (data) => data && (page.value = data))
// The window keeps its parts: what another one changed (a method ticked in Payments) is read again on the way back.
watch(() => props.active, (isActive) => isActive && page.value && request.reload())

const isOn = computed(() => Boolean(page.value?.enabled))
const groups = computed(() => page.value?.groups ?? [])
const requests = computed(() => page.value?.requests ?? [])
const figures = computed(() => {
  if (!isOn.value) return []
  const totals = page.value.totals
  return [
    { value: count(totals.resellers), label: __('Resellers') },
    { value: count(totals.groups), label: __('Groups', null, 'Customer groups figure') },
    { value: count(totals.requests), label: __('Requests', null, 'Account requests figure') },
  ]
})

// The switch is a field of the shop's settings, not of this page's own methods.
const { commit, values } = useSettingsTab('b2b', () => props.active)
const busy = ref('')

async function toggleWholesale(enabled) {
  busy.value = 'enabled'
  await commit('b2b_enabled', enabled ? 1 : 0, __('Wholesale'))
  await request.reload()
  b2bEnabled.value = Boolean(values.value.b2b_enabled)
  b2bQuotesEnabled.value = Boolean(values.value.b2b_enabled && page.value?.settings.quotes)
  busy.value = ''
}

const saveSettings = useAdminAction('wholesale.save_wholesale_settings')
const saveApi = useAdminAction('partner_api.save_partner_api_settings')
const addGroup = useAdminAction('wholesale.add_wholesale_group')

async function run(key, action, params) {
  busy.value = key
  try {
    const answer = await action.submit(params)
    if (!answer) return
    if (answer.groups) page.value = answer
    else await request.reload()
    toast.success(__('Saved'))
    return true
  } catch {
    // useAdminAction has already said why.
  } finally {
    busy.value = ''
  }
}

const save = (key, value) => run(key, saveSettings, { values: JSON.stringify({ [key]: value }) })

async function toggleQuotes(value) {
  await save('quotes', value)
  b2bQuotesEnabled.value = isOn.value && Boolean(page.value.settings.quotes)
}

// Every customer group of the ERP, as the payment methods list them; the ones already on the page are left out.
watch(isOn, (on) => on && !methodRules[ACCOUNT] && loadAllRules(), { immediate: true })
const groupsToAdd = computed(() => {
  const shown = new Set(groups.value.map((row) => row.group))
  return (methodRules[ACCOUNT]?.options.customer_groups ?? [])
    .filter((name) => !shown.has(name))
    .map((name) => ({ label: name, onClick: () => run('group', addGroup, { group: name }) }))
})

const lists = useAdminRead('settings.get_link_options', { params: { doctype: 'Price List' }, quiet: true })
const listOptions = computed(() => {
  const options = [...(lists.data ?? [])]
  const current = page.value?.default_wholesale_list
  if (current && !options.some((option) => option.value === current)) options.unshift({ label: current, value: current })
  return options
})
const priceGap = useAdminRead('b2b.get_wholesale_price_gap', {
  params: () => ({ price_list: page.value?.default_wholesale_list || '' }),
  refetch: true,
  quiet: true,
})

// The sentence is one string for the translator; what stands at {0} is written in bold.
const INVOICE_RULE = __(
  'The methods open to everyone stay open. The move to invoices happens when the first order is {0}; a customer who already paid an invoice has it from the start. An exceeded credit or a frozen account stops the order before it is made.',
).split('{0}')

const RANKS = [
  [__("The customer's list"), __('on their page')],
  [__("Their group's list"), ''],
  [__("The shop's list"), ''],
  [__('The default wholesale list'), ''],
]

const openedGroup = ref('')
const isGroupOpen = ref(false)
function openGroup(name) {
  openedGroup.value = name
  isGroupOpen.value = true
}

// The four things a group decides, in the order of its window.
const facts = (row) => [
  { label: __('Price list'), value: row.price_list || __('None of its own') },
  { label: __('Payments'), value: row.payments.join(', ') || __('As everyone') },
  { label: __('Deliveries'), value: row.deliveries.join(', ') || __('As everyone') },
  {
    label: __('First order'),
    value: row.first_order === 'transfer_first' ? __('Bank transfer first') : __('On an invoice from the first one'),
  },
]

function requestMeta(row) {
  return [row.city, row.received && __('received on {0}', [longDate(row.received)]), row.shop].filter(Boolean).join(' · ')
}

const companyTerms = computed(() => page.value?.company_terms?.payment_label ?? '')
const invoiceTerms = computed(() => page.value?.invoice_method.payment_label ?? '')

// Who is told of a request. The text is the merchant's own until it is saved: a refused address leaves the others typed.
const recipients = ref('')
watch(() => page.value?.settings.request_recipients, (saved) => (recipients.value = saved ?? ''), { immediate: true })
async function saveRecipients() {
  if (recipients.value.trim() === page.value.settings.request_recipients) return
  if (await save('request_recipients', recipients.value)) recipients.value = page.value.settings.request_recipients
}
// Whom it is while the merchant has chosen nobody: the address of the contact form, when there is one.
const contactAddress = computed(() => page.value?.settings.request_recipients_default ?? '')
const recipientsHint = computed(() =>
  contactAddress.value
    ? __('Several addresses: separate them with a comma. Left empty, requests go to {0}, the address of your contact form.', [contactAddress.value])
    : __('Several addresses: separate them with a comma. Left empty, no email leaves: only the bell tells the people who run the shop.'),
)

const goTo = (tab) => (settings.tab = tab)
</script>

<template>
  <!-- A shop whose server does not answer yet, or refuses, keeps the plain settings: they still work. -->
  <B2BSettings v-if="request.error && !page" :active="active" />

  <NeoSettingsPane
    v-else
    :title="__('Wholesale')"
    :sentence="__('Sell to businesses, at their prices and on their terms.')"
    :figures="figures"
  >
    <template v-if="page" #actions>
      <label class="flex items-center gap-3 text-base-medium">
        {{ isOn ? __('Selling to businesses is on') : __('Selling to businesses is off') }}
        <Switch
          size="sm"
          :aria-label="__('Sell to businesses')"
          :model-value="isOn"
          :disabled="busy === 'enabled'"
          @update:model-value="toggleWholesale"
        />
      </label>
    </template>

    <div v-if="!page" class="flex flex-col gap-4" aria-hidden="true">
      <Skeleton class="h-24 w-full rounded-xl" />
      <Skeleton class="h-72 w-full rounded-xl" />
    </div>

    <p v-else-if="!isOn" class="neo-note">
      <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>{{ __('Switched on, businesses can ask for an account on your shop. You approve each of them.') }}</span>
    </p>

    <template v-else>
      <section>
        <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
          <h3 class="neo-card__title">{{ __('What changes from one customer group to the next') }}</h3>
          <Dropdown v-if="groupsToAdd.length" :options="groupsToAdd" align="end">
            <button type="button" class="neo-textlink" :disabled="busy === 'group'">+ {{ __('Add a group') }}</button>
          </Dropdown>
        </div>
        <p class="neo-help m-0">
          {{ __('A reseller is a customer approved on their page, or a member of a group a shop admits.') }}
        </p>

        <div class="neo-set">
          <button
            v-for="row in groups"
            :key="row.group"
            type="button"
            class="neo-set__row neo-set__row--link w-full text-start"
            :aria-label="__('Open the group {0}', [row.group])"
            @click="openGroup(row.group)"
          >
            <span class="neo-set__text">
              <span class="neo-line__name">{{ row.group }}</span>
              <span class="neo-line__meta">
                {{ row.customers === 1 ? __('1 customer') : __('{0} customers', [count(row.customers)]) }}
                <template v-if="row.payment_label"> · {{ row.payment_label }}</template>
                <template v-else-if="companyTerms"> · {{ companyTerms }}</template>
              </span>
            </span>
            <span class="neo-facts">
              <span v-for="fact in facts(row)" :key="fact.label" class="neo-facts__one">
                <span class="neo-facts__label">{{ fact.label }}</span>
                {{ fact.value }}
              </span>
            </span>
            <span class="lucide-chevron-right size-4 shrink-0 text-ink-gray-6 rtl:rotate-180" aria-hidden="true" />
          </button>
          <p v-if="!groups.length" class="neo-help py-4">{{ __('No group yet: every reseller buys on the default list.') }}</p>
        </div>

        <p class="neo-help mt-3">
          {{ INVOICE_RULE[0] }}<strong>{{ __('paid', null, 'The first order of a business customer') }}</strong>{{ INVOICE_RULE[1] }}
        </p>

        <div class="neo-frame mt-3">
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <strong class="text-lg-semibold">{{ __('On an invoice') }}</strong>
            <span class="neo-pill neo-pill--ink">{{ __('B2B only') }}</span>
            <span v-if="page.invoice_method.enabled === false" class="neo-pill neo-pill--muted">{{ __('Not offered') }}</span>
            <strong class="w-full">{{ __('Never offered to the public, even when nothing is ticked.') }}</strong>
          </div>
          <div class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2">
            <span class="neo-frame__label">{{ __('In:') }}</span>
            <span v-if="!page.invoice_method.shops.length">{{ __('All shops') }}</span>
            <span v-for="shop in page.invoice_method.shops" :key="shop" class="neo-tag">{{ shop }}</span>
            <span class="neo-frame__label sm:ms-3">{{ __('For:') }}</span>
            <span v-if="!page.invoice_method.groups.length">{{ __('Resellers') }}</span>
            <span v-for="name in page.invoice_method.groups" :key="name" class="neo-tag">{{ name }}</span>
            <button type="button" class="neo-textlink sm:ms-auto" @click="goTo('payments')">{{ __('Tick in Payments') }} →</button>
          </div>
          <p v-if="invoiceTerms" class="neo-help mb-0 mt-2">
            {{ __("Its own delay, {0}, comes before the group's for every order paid this way.", [invoiceTerms]) }}
          </p>
        </div>
      </section>

      <section v-if="requests.length" class="neo-card neo-card--warn">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="neo-card__title">{{ __('Requests waiting') }}</h3>
          <span class="neo-pill neo-pill--warn">{{ __('{0} to answer', [requests.length]) }}</span>
        </div>
        <div v-for="row in requests" :key="row.customer" class="neo-row">
          <div class="min-w-0 flex-1">
            <p class="neo-line__name m-0">{{ row.title }}</p>
            <p class="neo-line__meta m-0">{{ requestMeta(row) }}</p>
          </div>
          <Button variant="outline" :label="__('See the request')" @click="router.push(customerRoute(row.customer))" />
        </div>
      </section>

      <!-- The server answers nothing here where nothing files a request (no Neoffice theme on the site). -->
      <section v-if="page.settings.request_recipients != null" class="neo-card">
        <h3 class="neo-card__title">{{ __('Business account requests') }}</h3>
        <label class="neo-row flex-wrap">
          <span class="min-w-0 flex-1 basis-64">
            <span class="neo-line__name block">{{ __('Sent to', null, 'Business account requests') }}</span>
            <span class="neo-line__meta block">{{ recipientsHint }}</span>
          </span>
          <Textarea
            v-model="recipients"
            class="w-full sm:w-72"
            :rows="2"
            inputmode="email"
            autocapitalize="off"
            spellcheck="false"
            :aria-label="__('Sent to', null, 'Business account requests')"
            :placeholder="contactAddress"
            :disabled="busy === 'request_recipients'"
            @change="saveRecipients"
          />
        </label>
      </section>

      <section class="neo-card">
        <h3 class="neo-card__title">{{ __('Which price wins') }}</h3>
        <p class="neo-help m-0">{{ __("The first one that exists, in the country's currency.") }}</p>
        <ol class="m-0 mt-2 list-none p-0">
          <li v-for="([label, hint], index) in RANKS" :key="label" class="neo-row">
            <span class="neo-num neo-num--outline" aria-hidden="true">{{ index + 1 }}</span>
            <span><strong>{{ label }}</strong> <span class="neo-line__meta">{{ hint }}</span></span>
          </li>
        </ol>
        <label class="neo-help mb-1 mt-3 block">{{ __('Default wholesale list') }}</label>
        <Select
          class="w-full max-w-xs"
          :options="listOptions"
          :model-value="page.default_wholesale_list || ''"
          :placeholder="__('Select price list')"
          :disabled="busy === 'default_wholesale_list'"
          @update:model-value="save('default_wholesale_list', $event)"
        />
        <p v-if="priceGap.data?.unpriced" class="neo-help mt-2 flex gap-2 text-ink-amber-7">
          <span class="lucide-triangle-alert mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span>{{ __('{0} of {1} products have no price on this list: wholesale buyers see “Price on request” and cannot order them.', [priceGap.data.unpriced, priceGap.data.total]) }}</span>
        </p>
      </section>

      <section class="neo-card">
        <h3 class="neo-card__title">{{ __('When ordering') }}</h3>
        <label class="neo-row">
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block">{{ __('Buyers may ask for a quote') }}</span>
            <span class="neo-line__meta block">{{ __('From their cart.') }}</span>
          </span>
          <Switch size="sm" :aria-label="__('Buyers may ask for a quote')" :model-value="page.settings.quotes" :disabled="busy === 'quotes'" @update:model-value="toggleQuotes" />
        </label>
        <label class="neo-row">
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block">{{ __('An order number is required') }}</span>
            <span class="neo-line__meta block">{{ __('Their own reference.') }}</span>
          </span>
          <Switch
            size="sm"
            :aria-label="__('An order number is required')"
            :model-value="page.settings.order_reference_required"
            :disabled="busy === 'order_reference_required'"
            @update:model-value="save('order_reference_required', $event)"
          />
        </label>
      </section>

      <section class="neo-card">
        <h3 class="neo-card__title">{{ __('Partner API') }}</h3>
        <label class="neo-row">
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block">{{ __('Resellers may connect their software') }}</span>
            <span class="neo-line__meta block">{{ __('Access is given one customer at a time, on their page.') }}</span>
          </span>
          <Switch
            size="sm"
            :aria-label="__('Resellers may connect their software')"
            :model-value="page.settings.partner_api"
            :disabled="busy === 'api'"
            @update:model-value="run('api', saveApi, { enabled: $event ? 1 : 0 })"
          />
        </label>
      </section>

      <section class="neo-card neo-card--sand">
        <h3 class="neo-card__title">{{ __('Set elsewhere') }}</h3>
        <div class="neo-row">
          <span class="min-w-0 flex-1">{{ __('Payments: which shops, which groups') }}</span>
          <button type="button" class="neo-textlink" @click="goTo('payments')">{{ __('Payments') }} →</button>
        </div>
        <div class="neo-row">
          <span class="min-w-0 flex-1">{{ __('Deliveries: price, shops, groups') }}</span>
          <button type="button" class="neo-textlink" @click="goTo('shipping')">{{ __('Delivery') }} →</button>
        </div>
        <div class="neo-row">
          <span class="min-w-0 flex-1">{{ __('Hidden prices, a shop for businesses, admitted groups') }}</span>
          <button type="button" class="neo-textlink" @click="goTo('shops')">{{ __('Shops') }} →</button>
        </div>
        <div v-if="page.settings.quotes" class="neo-row">
          <span class="min-w-0 flex-1">
            {{ page.quotes_waiting ? __('Quotes waiting: {0}', [page.quotes_waiting]) : __('Quotes waiting') }}
          </span>
          <button type="button" class="neo-textlink" @click="router.push('/quotes')">{{ __('Quotes') }} →</button>
        </div>
      </section>
    </template>
  </NeoSettingsPane>

  <WholesaleGroupDrawer
    v-if="openedGroup"
    :key="openedGroup"
    v-model:open="isGroupOpen"
    :group="openedGroup"
    :price-lists="lists.data ?? []"
    :company-terms="companyTerms"
    :invoice-terms="invoiceTerms"
    @saved="request.reload()"
    @removed="page = $event"
    @go="goTo"
  />
</template>
