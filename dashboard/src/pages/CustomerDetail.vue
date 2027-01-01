<script setup>
import { listRoute } from '../utils/useListQuery'
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
//// Neoffice — the head's name, state and tabs, the cards and the orders' table are ours (design board 08): what upstream needed for its own is gone
import { Button, Dropdown, ScrollArea, Skeleton, dayjs } from 'frappe-ui'
import { BarChart } from 'frappe-ui/charts'
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import ReportStats from '../components/ReportStats.vue'
//// Neoffice — StatusBadge left with upstream's orders
import Thumb from '../components/Thumb.vue'
import EmptyState from '../components/EmptyState.vue'
import PluginActionDialog from '../components/PluginActionDialog.vue'
import PluginSlot from '../components/PluginSlot.vue'
import RecordActivity from '../components/RecordActivity.vue'
//// Neoffice — our cards in place of CustomerPanel and CustomerB2BCard, whose files stay for the merges
import NeoRecordHead from '../components/neo/NeoRecordHead.vue'
import CustomerAllOrders from '../components/customer/CustomerAllOrders.vue'
import CustomerApiCard from '../components/customer/CustomerApiCard.vue'
//// Neoffice — the catalogues a reseller makes
import CustomerCataloguesCard from '../components/customer/CustomerCataloguesCard.vue'
//// Neoffice — the cards of the design board 08
import CustomerContactCard from '../components/customer/CustomerContactCard.vue'
import CustomerNote from '../components/customer/CustomerNote.vue'
import CustomerOrders from '../components/customer/CustomerOrders.vue'
import CustomerWholesaleCard from '../components/customer/CustomerWholesaleCard.vue'
import { chartMonths, factsOf, firstNameOf, lifecycleOf, orderCountNote } from '../components/customer/customerView' //// Neoffice
import { useRecordTab } from '../utils/recordTab'
import { useAdminRead } from '../data/api'
import { b2bEnabled } from '../data/boot'
import { erpnextLink } from '../data/erpnext'
import { emailCustomer } from '../data/recordEmail'
import { errorMessage } from '../data/errors'
//// Neoffice — a customer's file reads what they spent, bought and saved to the centime: 251.01 reads CHF251.01, never CHF251.
//// Upstream's `money` rounds to whole units. To remove when upstream's `money` keeps the cents of an amount that has some.
import { bareMoney, count, discountMoney, longDate, exactMoney as money, shortDate, symbolFor } from '../data/format' // //// Neoffice — bareMoney and symbolFor write the head's figure
import { orderRoute, productRoute } from '../ia/routes'
import { useRecordPlugins } from '../data/recordPlugins'
import { __ } from '../data/translation'

const route = useRoute()

const customerRequest = useAdminRead('customers.get_customer', {
  params: () => ({ customer: route.params.id }),
  refetch: true,
})

const customer = computed(() => customerRequest.data)
const theirOrders = computed(() => customer.value?.recent_orders ?? [])
const topProducts = computed(() => customer.value?.top_products ?? [])
const discountUses = computed(() => customer.value?.discount_uses ?? [])
const hasOrders = computed(() => Boolean(customer.value?.orders))
//// Neoffice — upstream reads here the customer's cards of its own gift card engine, which is not in service: ours are in « Gift cards ».
// Set once per customer from the profile payload, so the card never jumps on load or after approval.
const wholesaleOnTop = ref(false)
//// Neoffice — only a request to answer goes first, and only where the page has one column
watch(() => customer.value?.id, () => (wholesaleOnTop.value = customer.value?.b2b_status === 'Pending'), { immediate: true })

const loadFailure = computed(() =>
  customerRequest.error
    ? {
        icon: 'lucide-triangle-alert',
        title: __('Could not load this customer'),
        description: errorMessage(customerRequest.error),
      }
    : {
        icon: 'lucide-search-x',
        title: __('Customer not found'),
        description: __('No customer matches {0}. They may have been deleted or merged.', [route.params.id]),
      },
)

const lifecycle = computed(() => {
  const { last_order } = customer.value
  return lifecycleOf(customer.value, last_order ? dayjs().diff(dayjs(last_order), 'day') : null)
})

// Each tile's second line says what its number means, so no tile carries a blank line. The Orders
// note lists the parts of its count; cancelled orders are listed below but kept out of every figure.
const stats = computed(() => {
  const record = customer.value
  return [
    {
      //// Neoffice — the count is of website orders
      label: __('Website orders'),
      value: count(record.orders),
      note: record.spent === undefined ? null : orderCountNote(record),
      subnote: record.cancelled_orders ? __('Plus {0} cancelled', [record.cancelled_orders]) : null,
    },
    ...(record.spent === undefined ? [] : [
      { label: __('Spent'), value: money(record.spent), note: __('After refunds') },
      {
        label: __('Avg order'),
        value: record.paid_orders ? money(record.average_order) : '—',
        note: record.paid_orders ? __('Per order with net receipts') : __('No paid orders'),
      },
    ]),
    { label: __('Last order'), value: shortDate(record.last_order), note: record.last_order && dayjs(record.last_order).isSame(dayjs(), 'day') ? __('Today') : null },
  ]
})

const spentByMonth = computed(() => chartMonths(customer.value?.spent_by_month ?? []))

//// Neoffice — the head: the reseller's state comes before how often they buy, and the figure is this year's
const parents = [
  { label: __('Shop'), route: '/' },
  { label: __('Customers'), route: listRoute('/customers') },
]
const headState = computed(() => {
  const b2b = customer.value.b2b_status
  if (b2bEnabled.value && b2b === 'Approved') return { label: __('Reseller'), tone: 'success' }
  if (b2bEnabled.value && b2b === 'Pending') return { label: __('Asks to be a reseller'), tone: 'warn' }
  return hasOrders.value && lifecycle.value ? { ...lifecycle.value, tone: 'muted' } : null
})
const sinceLine = computed(() => {
  const { city, since } = customer.value
  return city ? `${city} · ${__('customer since {0}', [longDate(since)])}` : __('Customer since {0}', [longDate(since)])
})
//// Neoffice — what they ordered in the shop since January, paid or not (board 08): the orders taken in the ERP are not in it,
//// and the caption says so.
const boughtThisYear = computed(() => (hasOrders.value ? customer.value.bought_this_year : null))
const headFigure = computed(() => {
  const amount = boughtThisYear.value
  if (amount == null) return ''
  return Number.isInteger(amount) ? count(amount) : bareMoney(amount)
})
//// Neoffice — see boughtThisYear
const figureLabel = `${symbolFor()} · ${__('bought in the shop in {0}', [new Date().getFullYear()])}`
const tabs = computed(() =>
  [
    { id: 'details', label: __('Details') },
    placedOrders.value > 0 && { id: 'orders', label: __('Orders') },
    { id: 'activity', label: __('Activity') },
  ].filter(Boolean),
)
const tab = useRecordTab(tabs)
const facts = computed(() => factsOf(customer.value, longDate))
////

const firstName = computed(() => firstNameOf(customer.value.name) || customer.value.name)

function emailThem() {
  emailCustomer('Customer', customer.value.id, customer.value.email)
}

// The note saves itself; the record keeps the saved text so the rail shows it if it remounts.
function onNoteSaved(note) {
  customer.value.note = note
}

//// Neoffice — see CustomerGroup.vue
function onGroupSaved(group) {
  customer.value.customer_group = group
}
////

const { cards, actionGroup, openAction, record, reload: reloadPlugins } = useRecordPlugins(
  'customer',
  'Customer',
  () => route.params.id,
  { onReload: () => customerRequest.reload() },
)

const moreActions = computed(() =>
  [
    {
      group: __('Customer'),
      options: [
        {
          label: __('Email customer'),
          icon: 'lucide-mail',
          condition: () => Boolean(customer.value?.email),
          onClick: emailThem,
        },
      ],
    },
    actionGroup.value,
    // The full record in ERPNext is a last resort for a small shop owner, so it comes last.
    {
      group: 'ERPNext',
      hideLabel: true,
      options: [
        {
          label: __('Open in ERPNext'),
          icon: 'lucide-external-link',
          onClick: () => window.open(erpnextLink('Customer', customer.value.id), '_blank', 'noopener'),
        },
      ],
    },
  ].filter(Boolean),
)

//// Neoffice — the payment's words and the phone's title are in our table and head; no rail beside the page, so nothing folds
// The rows are the top few products, so the caption says when the unit total covers more than them.
const mostBoughtCaption = computed(() => {
  const { units, product_count: productCount } = customer.value
  const allTime = __('{0} all time', [unitCount(units)])
  if (productCount <= topProducts.value.length) return allTime
  return __('Top {0} of {1} products · {2}', [topProducts.value.length, productCount, allTime])
})

// Recent orders holds the newest few (customers.CUSTOMER_ORDER_LIMIT); the Orders tab reads further, cancelled ones too.
//// Neoffice — nothing before the page is read, or when the account cannot read orders
const placedOrders = computed(() => (customer.value?.orders ?? 0) + (customer.value?.cancelled_orders ?? 0))

const unitCount = (value) => (value === 1 ? __('1 unit') : __('{0} units', [count(value)]))
</script>

<template>
  <template v-if="customer">
    <!-- //// Neoffice — the band with the name, the year's figure and the tabs (design board 08); upstream has a line of breadcrumbs -->
    <NeoRecordHead
      v-model:tab="tab"
      :title="customer.name"
      :parents="parents"
      :state="headState"
      :meta="sinceLine"
      :figure="headFigure"
      :figure-label="figureLabel"
      :tabs="tabs"
    >
      <template #actions>
        <Dropdown :options="moreActions" align="end">
          <Button icon="lucide-ellipsis" :label="__('More actions')" />
        </Dropdown>
      </template>
    </NeoRecordHead>

    <!-- //// Neoffice — one pane, its cards by tab; upstream scrolls the page and a rail apart -->
    <div class="flex min-h-0 flex-1 sm:overflow-hidden">
      <ScrollArea v-scroll-fade class="min-w-0 flex-1 max-sm:!overflow-visible" viewport-class="max-sm:!overflow-visible">
        <div class="neo-record">
          <!-- //// Neoffice — v-show: a tab left keeps what was typed in it -->
          <div v-show="tab === 'details'" class="neo-record__columns" role="tabpanel" :aria-label="__('Details')">
            <div class="neo-record__main">
              <section v-if="!hasOrders && customer.orders !== undefined" class="rounded-5 border border-outline-gray-1">
                <!-- //// Neoffice — the whole name: the first word of a company's is not its first name. -->
                <EmptyState
                  icon="lucide-shopping-bag"
                  :title="__('{0} has not ordered yet', [customer.name])"
                  :description="__('Their orders, spending, and favourite products will show here.')"
                  compact
                >
                  <Button
                    v-if="customer.email"
                    class="mt-1.5"
                    :label="__('Email {0}', [firstName])"
                    icon-left="lucide-mail"
                    @click="emailThem"
                  />
                </EmptyState>
              </section>
              <!-- //// Neoffice — a table with the channel; upstream lists them under the figures -->
              <section v-if="theirOrders.length" class="neo-card">
                <div class="flex items-baseline justify-between gap-3">
                  <h2 class="neo-card__title">{{ __('Recent orders') }}</h2>
                  <button v-if="placedOrders > theirOrders.length" type="button" class="neo-textlink shrink-0" @click="tab = 'orders'">
                    {{ __('View all orders') }} →
                  </button>
                </div>
                <CustomerOrders :orders="theirOrders" />
              </section>
              <CustomerContactCard :key="customer.id" :customer="customer" @group-saved="onGroupSaved" />
              <section class="neo-card">
                <CustomerNote :key="customer.id" :customer="customer.id" :note="customer.note" @saved="onNoteSaved" />
              </section>
            </div>
            <div class="neo-record__side" :class="{ 'neo-record__side--first': wholesaleOnTop }">
              <CustomerWholesaleCard
                v-if="b2bEnabled"
                :key="customer.id"
                :customer="customer"
                @changed="customerRequest.reload()"
                @group-saved="onGroupSaved"
                @orders="tab = 'orders'"
              />
              <CustomerApiCard :key="customer.id" :customer-id="customer.id" :customer-name="customer.name" />
              <!-- //// Neoffice — the catalogues a reseller makes: the right, the links, the cut -->
              <CustomerCataloguesCard :key="customer.id" :customer-id="customer.id" :customer-name="customer.name" />
              <PluginSlot v-if="cards.length" :entries="cards" :record="record" frame="stack" @reload="reloadPlugins" />
            </div>
          </div>

          <!-- //// Neoffice — read when it opens: a chart measures itself, and a hidden one has no width -->
          <div v-if="tab === 'orders'" class="neo-record__main" role="tabpanel" :aria-label="__('Orders')">
            <ReportStats v-if="hasOrders" :stats="stats" wide-from="lg" />
            <CustomerAllOrders :key="customer.id" :customer-id="customer.id" :recent="theirOrders" />
            <section v-if="facts.length" class="neo-card">
              <h2 class="neo-card__title">{{ __('At a glance') }}</h2>
              <dl class="neo-facts">
                <div v-for="fact in facts" :key="fact.label" class="neo-facts__row">
                  <dt>{{ fact.label }}</dt>
                  <dd><strong :class="{ capitalize: fact.capitalize }">{{ fact.value }}</strong></dd>
                </div>
              </dl>
            </section>

            <section v-if="spentByMonth.length" class="rounded-5 border border-outline-gray-1 p-4">
              <div class="flex items-baseline justify-between">
                <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Spent by month') }}</h2>
                <span class="text-sm text-ink-gray-6">{{ __('Last {0} months', [spentByMonth.length]) }}</span>
              </div>
              <div class="mt-2 h-40">
                <BarChart :data="spentByMonth" x="label" :y="['spent']" palette="categorical" />
              </div>
            </section>

            <!-- //// Neoffice — the orders are above, in our table -->
            <!-- Ranked by units kept from paid orders over the customer's whole history, one row per product. -->
            <section v-if="topProducts.length">
              <div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Most bought') }}</h2>
                <span class="text-sm text-ink-gray-6 tabular-nums">{{ mostBoughtCaption }}</span>
              </div>
              <ul class="mt-2 divide-y divide-outline-gray-1 rounded-5 border border-outline-gray-1">
                <li v-for="product in topProducts" :key="product.product">
                  <router-link
                    :to="productRoute(product.product)"
                    class="flex items-center gap-3 rounded-4 px-4 py-2.5 hover:bg-surface-gray-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-3"
                  >
                    <Thumb :image="product.image" size="size-9" />
                    <div class="min-w-0 flex-1">
                      <p class="truncate text-base text-ink-gray-8">{{ product.name }}</p>
                      <p v-if="product.variants.length" class="mt-0.5 truncate text-sm text-ink-gray-6">
                        {{ product.variants.join(', ') }}
                      </p>
                    </div>
                    <div class="shrink-0 text-end">
                      <p class="text-base text-ink-gray-8 tabular-nums">{{ unitCount(product.units) }}</p>
                      <p class="mt-0.5 text-sm text-ink-gray-6 tabular-nums">{{ money(product.spend) }}</p>
                    </div>
                    <span class="lucide-chevron-right size-4 shrink-0 text-ink-gray-4 rtl:-scale-x-100" aria-hidden="true" />
                  </router-link>
                </li>
              </ul>
            </section>

            <!-- //// Neoffice — the contact, the group and the note are on the first tab -->
            <section v-if="discountUses.length">
              <div class="flex items-baseline justify-between">
                <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Discounts used') }}</h2>
                <span class="text-sm text-ink-gray-6">{{ __('{0} saved all time', [money(customer.discount_saved)]) }}</span>
              </div>
              <ul class="mt-2 divide-y divide-outline-gray-1 rounded-5 border border-outline-gray-1">
                <li v-for="use in discountUses" :key="`${use.sales_order || use.sales_invoice}-${use.code}-${use.title}`">
                  <!-- //// Neoffice — a sale billed straight at the desk has no order to open -->
                  <component
                    :is="use.sales_order ? 'router-link' : 'div'"
                    :to="use.sales_order ? orderRoute(use.sales_order) : undefined"
                    class="flex items-center gap-4 rounded-4 px-4 py-2.5 hover:bg-surface-gray-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-3"
                  >
                    <div class="min-w-0 flex-1">
                      <p class="truncate text-base text-ink-gray-8">{{ use.code || use.title || __('Discount') }}</p>
                      <!-- //// Neoffice — the order's name, or the invoice's -->
                      <p class="mt-0.5 truncate text-sm text-ink-gray-6">
                        {{ use.sales_order || use.sales_invoice }} · {{ shortDate(use.used_on) }}
                      </p>
                    </div>
                    <!-- //// Neoffice — `discountMoney` alone rounds to whole units: it gets the function that keeps the centimes -->
                    <p class="shrink-0 text-end text-base text-ink-gray-8 tabular-nums">
                      {{ discountMoney(use.amount, money) }}
                    </p>
                    <!-- //// Neoffice — no chevron where there is no order to open -->
                    <span v-if="use.sales_order" class="lucide-chevron-right size-4 shrink-0 text-ink-gray-4 rtl:-scale-x-100" aria-hidden="true" />
                  </component>
                </li>
              </ul>
            </section>

            <!-- //// Neoffice — wholesale, the API and the plugins' cards are on the first tab -->
          </div>

          <div v-show="tab === 'activity'" class="neo-card" role="tabpanel" :aria-label="__('Activity')">
            <!-- Activity and its comment box close the page, as on Order and Product detail. -->
            <!-- //// Neoffice — in a card of its own: no room above it -->
            <RecordActivity
              :key="customer.id"
              doctype="Customer"
              :name="customer.id"
              :empty-label="__('No comments or emails yet.')"
            />
          </div>
          <!-- //// Neoffice -->
        </div>
      </ScrollArea>
    </div>

    <PluginActionDialog v-model:entry="openAction" :record="record" @reload="reloadPlugins" />
  </template>

  <template v-else-if="customerRequest.loading">
    <!-- //// Neoffice — the same band and columns while the record is read -->
    <NeoRecordHead v-model:tab="tab" :title="route.params.id" :parents="parents" :tabs="tabs" loading />
    <div class="min-h-0 flex-1 sm:overflow-hidden">
      <div class="neo-record">
        <div class="neo-record__columns">
          <div v-for="column in 2" :key="column" :class="column === 1 ? 'neo-record__main' : 'neo-record__side'">
            <section v-for="placeholder in 2" :key="placeholder" class="neo-card">
              <!-- //// Neoffice -->
              <Skeleton class="h-5 w-32 rounded-4" />
              <Skeleton class="mt-4 h-8 rounded-4" />
              <Skeleton class="mt-3 h-8 rounded-4" />
            </section>
          </div>
        </div>
      </div>
    </div>
  </template>

  <!-- The request has settled with nothing to show. Without this branch a bad id
       or a refusal falls through every branch above and paints an empty screen. -->
  <template v-else>
    <!-- //// Neoffice — the list is the website's customers -->
    <AppPageHeader
      :title="route.params.id"
      :back-to="listRoute('/customers')"
      :breadcrumbs="[{ label: __('Website customers'), route: listRoute('/customers') }, { label: route.params.id }]"
    />

    <PageBody width="narrow">
      <EmptyState
        :icon="loadFailure.icon"
        :title="loadFailure.title"
        :description="loadFailure.description"
      >
        <Button :label="__('Back to customers')" variant="subtle" theme="gray" route="/customers" />
      </EmptyState>
    </PageBody>
  </template>
</template>
