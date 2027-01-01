<script setup>
import { computed, ref } from 'vue'
import { useClipboard } from '@vueuse/core'
import { Avatar, Badge, Button, Tooltip, toast } from 'frappe-ui'
import { discountMoney, initialOf, moneyIn, quoteDisplayId, shortDate } from '../../data/format'
import { erpnextLink } from '../../data/erpnext'
import { emailCustomer } from '../../data/recordEmail'
import { __ } from '../../data/translation'
import { customerRoute, giftCardRoute, quoteRoute } from '../../ia/routes'
import { orderCountLine } from '../customer/customerView'
import { addressedTo } from './deliveryRecipient' //// Neoffice
import { emailBreakParts, orderDueAmount, whenTime } from './fulfilmentView'
//// Neoffice
import PickupPlace from './PickupPlace.vue'

/** What was paid, who bought it, where it goes. Right rail on xl+, folded card below xl. */
const props = defineProps({
  order: { type: Object, required: true },
  stacked: { type: Boolean, default: false },
})

const money = (amount) => moneyIn(amount, props.order.currency)
const emit = defineEmits(['record-payment'])

const showBreakdown = ref(false)
const isCancelled = computed(() => props.order.state?.key === 'cancelled')
const payments = computed(() => props.order.payments ?? [])
const refunds = computed(() => props.order.refunds ?? [])
const due = computed(() => orderDueAmount(props.order))
const paid = computed(() => Number(props.order.paid_amount) || 0)
//// Neoffice — nobody paid an order at 0, or sent back unpaid: upstream wrote « Paid in full », the server words it.
const settledLabel = computed(() => {
  const state = props.order.payment_state
  return (!paid.value && ['paid', 'not_charged'].includes(state?.key) && state.label) || __('Paid in full')
})

/** One payment covering the order with no refunds reads as a single quiet line. */
const paidInOne = computed(
  () => due.value <= 0 && payments.value.length === 1 && refunds.value.length === 0 && !isCancelled.value,
)

const shippingBeforeDiscount = computed(
  () =>
    (Number(props.order.shipping) || 0) +
    (props.order.shipping_discounts ?? []).reduce((sum, row) => sum + (Number(row.amount) || 0), 0),
)

const addressLines = computed(() =>
  String(props.order.shipping_address ?? '')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean),
)

const emailParts = computed(() => emailBreakParts(props.order.email))

const customerSubline = computed(() => {
  const summary = props.order.customer_summary
  if (!summary?.orders) return ''
  if (summary.orders === 1) return __('First order')
  const line = orderCountLine(summary)
  return summary.spent > 0 ? __('{0} · {1} spent', [line, moneyIn(summary.spent, summary.currency)]) : line
})

const paymentLine = (payment) => `${__(payment.method)} · ${whenTime(payment.at)}` //// Neoffice — upstream: always in English

const { copy } = useClipboard({ legacy: true })
async function copyText(text, label) {
  await copy(text)
  toast.success(__('{0} copied', [label]), { duration: 2000 })
}

function copyFullAddress() {
  const to = addressedTo(props.order) //// Neoffice — the recipient
  const parts = [to.customer, ...addressLines.value, to.phone].filter(Boolean)
  copyText(parts.join('\n'), __('Address'))
}
</script>

<template>
  <div
    class="divide-y divide-outline-gray-1"
    :class="{ 'sm:grid sm:grid-cols-2 sm:divide-x sm:divide-y-0': stacked }"
  >
    <section class="min-w-0 px-4 pb-4" :class="stacked ? 'pt-4' : 'pt-5'" :aria-label="__('Payment')">
      <div class="flex items-center justify-between">
        <p class="text-sm text-ink-gray-6">{{ __('Order total') }}</p>
        <button
          type="button"
          class="-me-1 inline-flex items-center gap-0.5 rounded px-1 text-sm text-ink-gray-5 hover:text-ink-gray-8 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-3"
          :aria-expanded="showBreakdown"
          @click="showBreakdown = !showBreakdown"
        >
          {{ __('Breakdown') }}<span :class="showBreakdown ? 'lucide-chevron-up' : 'lucide-chevron-down'" class="size-3.5" aria-hidden="true" />
        </button>
      </div>
      <p
        class="mt-1 text-xl font-semibold tabular-nums"
        :class="isCancelled ? 'text-ink-gray-5 line-through' : 'text-ink-gray-9'"
      >
        {{ money(order.payable_total ?? order.grand_total) }}
      </p>

      <dl v-if="showBreakdown" class="mt-3 space-y-1.5 rounded-4 bg-surface-gray-1 px-3 py-2.5 text-sm">
        <div class="flex justify-between gap-2">
          <dt class="text-ink-gray-6">{{ __('Items') }}</dt>
          <dd class="tabular-nums text-ink-gray-8">{{ money(order.items_total) }}</dd>
        </div>
        <div
          v-for="(discount, index) in order.order_discounts"
          :key="`od-${index}-${discount.label}`"
          class="flex justify-between gap-2"
        >
          <dt class="min-w-0 truncate text-ink-gray-6">
            {{ __('Discount') }}<span v-if="discount.label"> · {{ discount.label }}</span>
          </dt>
          <dd class="shrink-0 tabular-nums text-ink-gray-8">{{ discountMoney(discount.amount, money) }}</dd>
        </div>
        <!-- //// Neoffice — a fee on an order that ships nothing is said too: the lines add up to the total -->
        <div v-if="order.needs_shipping || shippingBeforeDiscount" class="flex justify-between gap-2">
          <dt class="text-ink-gray-6">{{ order.is_store_pickup ? __('Store pickup') : __('Shipping') }}</dt>
          <dd class="tabular-nums text-ink-gray-8">
            {{ shippingBeforeDiscount ? money(shippingBeforeDiscount) : __('Free') }}
          </dd>
        </div>
        <div
          v-for="(discount, index) in order.shipping_discounts"
          :key="`sd-${index}-${discount.label}`"
          class="flex justify-between gap-2"
        >
          <dt class="min-w-0 truncate text-ink-gray-6">
            {{ __('Shipping discount') }}<span v-if="discount.label"> · {{ discount.label }}</span>
          </dt>
          <dd class="shrink-0 tabular-nums text-ink-gray-8">{{ discountMoney(discount.amount, money) }}</dd>
        </div>
        <div v-if="order.cod_charge" class="flex justify-between gap-2">
          <dt class="text-ink-gray-6">{{ __('Cash on delivery charge') }}</dt>
          <dd class="tabular-nums text-ink-gray-8">{{ money(order.cod_charge) }}</dd>
        </div>
        <div class="flex justify-between gap-2">
          <dt class="text-ink-gray-6">{{ __('Tax') }}</dt>
          <dd class="tabular-nums text-ink-gray-8">{{ money(order.tax) }}</dd>
        </div>
        <div v-for="fee in order.plugin_fees" :key="fee.description" class="flex justify-between gap-2">
          <dt class="min-w-0 truncate text-ink-gray-6">{{ fee.description }}</dt>
          <dd class="shrink-0 tabular-nums text-ink-gray-8">{{ money(fee.amount) }}</dd>
        </div>
        <div v-if="order.rounding_adjustment" class="flex justify-between gap-2">
          <dt class="text-ink-gray-6">{{ __('Rounding') }}</dt>
          <dd class="tabular-nums text-ink-gray-8">{{ money(order.rounding_adjustment) }}</dd>
        </div>
        <template v-if="paidInOne">
          <div
            v-for="payment in payments"
            :key="payment.id"
            class="flex justify-between gap-2 border-t border-outline-gray-2 pt-1.5"
          >
            <dt class="min-w-0 truncate text-ink-gray-6">
              <!-- //// Neoffice — the method is a word of the ERP: it is translated here -->
              <template v-if="payment.masked_code">
                {{ __(payment.method) }} · <span dir="ltr" class="font-mono">{{ payment.masked_code }}</span>
              </template>
              <!-- //// Neoffice -->
              <template v-else>{{ payment.reference || __(payment.method) }}</template>
            </dt>
            <dd class="tabular-nums text-ink-gray-8">{{ money(payment.amount) }}</dd>
          </div>
        </template>
      </dl>

      <!-- //// Neoffice — one sentence that wraps: in French upstream's boxes broke the first in two and cut the second. -->
      <p v-if="paidInOne" class="mt-3 flex items-start gap-1.5 text-p-sm">
        <span class="lucide-circle-check mt-0.5 size-4 shrink-0 text-ink-green-6" aria-hidden="true" />
        <span class="min-w-0 text-ink-gray-6">
          <span class="font-medium text-ink-green-7">{{ __('Paid in full') }}</span>
          <template v-if="payments[0].gift_card && payments[0].masked_code">
            · {{ __(payments[0].method) }}
            <router-link
              :to="giftCardRoute(payments[0].gift_card)"
              dir="ltr"
              class="font-mono font-medium text-ink-gray-8 hover:underline"
            >
              {{ payments[0].masked_code }}
            </router-link>
          </template>
          <template v-else> · {{ paymentLine(payments[0]) }}</template>
        </span>
      </p>

      <template v-else-if="!isCancelled || payments.length || refunds.length">
        <ul v-if="payments.length || refunds.length" class="mt-3 space-y-2.5">
          <li v-for="payment in payments" :key="payment.id" class="flex items-start gap-2">
            <span class="lucide-circle-check mt-0.5 size-4 shrink-0 text-ink-green-6" aria-hidden="true" />
            <div class="min-w-0 flex-1">
              <p class="text-sm text-ink-gray-8">
                {{ __(payment.method) }}<!-- //// Neoffice — see paymentLine -->
                <router-link
                  v-if="payment.gift_card && payment.masked_code"
                  :to="giftCardRoute(payment.gift_card)"
                  dir="ltr"
                  class="ms-1 font-mono font-medium text-ink-gray-9 hover:underline"
                >
                  {{ payment.masked_code }}
                </router-link>
              </p>
              <p class="truncate text-sm text-ink-gray-5">
                {{ whenTime(payment.at) }}<template v-if="payment.reference && !payment.gift_card"> · {{ payment.reference }}</template>
              </p>
            </div>
            <span class="text-sm tabular-nums text-ink-gray-8">{{ money(payment.amount) }}</span>
          </li>
          <li v-for="refund in refunds" :key="refund.name" class="flex items-start gap-2">
            <span class="lucide-rotate-ccw mt-0.5 size-4 shrink-0 text-ink-gray-5" aria-hidden="true" />
            <div class="min-w-0 flex-1">
              <p class="text-sm text-ink-gray-8">{{ __('Refunded') }}</p>
              <!-- //// Neoffice — what a gift card paid goes back on the card: its own page says it. -->
              <router-link
                v-if="refund.on_gift_card"
                :to="{ name: 'GiftCards', query: { card: refund.name } }"
                class="inline-flex items-center gap-0.5 text-sm text-ink-gray-5 hover:text-ink-gray-8 hover:underline"
              >
                {{ __('Gift card') }} · {{ shortDate(refund.date) }}
              </router-link>
              <!-- //// Neoffice — `v-else`: any other refund is a payment of the ERP. -->
              <a
                v-else
                :href="erpnextLink('Payment Entry', refund.name)"
                target="_blank"
                rel="noopener"
                class="inline-flex items-center gap-0.5 text-sm text-ink-gray-5 hover:text-ink-gray-8 hover:underline"
              >
                {{ shortDate(refund.date) }}<span class="lucide-arrow-up-right size-3" aria-hidden="true" />
              </a>
            </div>
            <span class="text-sm tabular-nums text-ink-gray-8">{{ discountMoney(refund.amount, money) }}</span>
          </li>
        </ul>

        <div
          v-if="!isCancelled"
          class="mt-3 flex items-center justify-between border-t border-outline-gray-1 pt-3"
        >
          <span v-if="due > 0" class="text-base font-medium text-ink-amber-7">
            {{ order.is_cod || order.pickup ? __('To collect') : __('Still due') }}<!-- //// Neoffice — pickup -->
          </span>
          <span v-else-if="refunds.length || order.payment_state?.key === 'not_charged'" class="text-base font-medium text-ink-gray-7">
            {{ refunds.length ? __('Net payment') : settledLabel }}<!-- //// Neoffice — sent back unpaid -->
          </span>
          <span v-else class="inline-flex items-center gap-1.5 text-base font-medium text-ink-green-7">
            <span class="lucide-circle-check size-4 text-ink-green-6" aria-hidden="true" />{{ settledLabel }}<!-- //// Neoffice — see settledLabel -->
          </span>
          <span class="text-base font-semibold tabular-nums text-ink-gray-9">
            {{
              money(
                due > 0
                  ? due
                  : refunds.length
                    ? Math.max(paid - (Number(order.refunded_amount) || 0), 0)
                    : paid,
              )
            }}
          </span>
        </div>

        <p v-if="order.is_cod && due > 0 && !isCancelled" class="mt-1 text-sm text-ink-gray-5">
          {{ order.is_store_pickup ? __('Collected at pickup.') : __("Cash on delivery. Collected when it's delivered.") }}
        </p>

        <!-- //// Neoffice — paid when its buyer comes for it -->
        <p v-if="order.pickup?.pays_there && due > 0 && !isCancelled" class="mt-1 text-sm text-ink-gray-5">
          {{ __('Paid at pickup: cash, card or TWINT.') }}
        </p>

        <Button
          v-if="order.can_record_payment && due > 0 && !isCancelled"
          class="mt-3 w-full"
          variant="subtle"
          :label="order.pickup ? __('Collect the payment', null, 'Store pickup') : __('Record payment') /* //// Neoffice — pickup */"
          @click="emit('record-payment')"
        />
      </template>

      <div
        v-if="order.b2b_quote"
        class="mt-3 flex items-center justify-between gap-2 border-t border-outline-gray-1 pt-3 text-sm"
      >
        <span class="text-ink-gray-6">{{ __('Quote') }}</span>
        <router-link
          :to="quoteRoute(order.b2b_quote)"
          class="inline-flex items-center gap-1 font-medium text-ink-gray-9 underline decoration-outline-gray-3 underline-offset-2 hover:decoration-ink-gray-8"
        >
          <span>{{ quoteDisplayId(order.b2b_quote) }}</span>
          <span class="lucide-arrow-right size-3.5 text-ink-gray-5 rtl:rotate-180" aria-hidden="true" />
        </router-link>
      </div>
    </section>

    <div class="min-w-0 divide-y divide-outline-gray-1">
      <section class="min-w-0 space-y-2 px-4 py-4" :aria-label="__('Customer')">
        <p class="text-sm text-ink-gray-6">{{ __('Customer') }}</p>
        <router-link
          :to="customerRoute(order.customer_id)"
          class="group flex items-start gap-2.5 rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-3"
        >
          <Avatar :label="order.customer" size="lg" class="mt-0.5 shrink-0">
            <span class="flex size-full items-center justify-center">{{ initialOf(order.customer) }}</span>
          </Avatar>
          <div class="min-w-0">
            <p class="line-clamp-2 break-words text-base font-medium text-ink-gray-9 group-hover:underline" :title="order.customer">
              {{ order.customer }}
            </p>
            <p v-if="customerSubline" class="text-sm tabular-nums text-ink-gray-5">{{ customerSubline }}</p>
          </div>
        </router-link>

        <div v-if="order.email" class="group flex items-start gap-2 text-sm">
          <span class="lucide-mail mt-1.5 size-3.5 shrink-0 text-ink-gray-5" aria-hidden="true" />
          <button
            type="button"
            class="min-w-0 flex-1 pt-1 text-start text-ink-gray-8 [overflow-wrap:anywhere] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-3"
            :title="__('Email {0}', [order.email])"
            @click="emailCustomer('Sales Order', order.name, order.email)"
          >
            <template v-for="(part, index) in emailParts" :key="index"><wbr v-if="index" />{{ part }}</template>
          </button>
          <Tooltip :text="__('Copy email')">
            <Button
              variant="ghost"
              size="sm"
              icon="lucide-copy"
              :label="__('Copy email')"
              class="-me-1 !text-ink-gray-5 transition-opacity duration-150 hover:!text-ink-gray-8 can-hover:opacity-0 can-hover:group-hover:opacity-100 can-hover:group-focus-within:opacity-100"
              @click="copyText(order.email, __('Email'))"
            />
          </Tooltip>
        </div>

        <div v-if="order.phone" class="group flex items-start gap-2 text-sm text-ink-gray-8">
          <span class="lucide-phone mt-1.5 size-3.5 shrink-0 text-ink-gray-5" aria-hidden="true" />
          <a
            :href="`tel:${order.phone}`"
            class="min-w-0 flex-1 pt-1 tabular-nums hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-3"
          >
            {{ order.phone }}
          </a>
          <Tooltip :text="__('Copy phone')">
            <Button
              variant="ghost"
              size="sm"
              icon="lucide-copy"
              :label="__('Copy phone')"
              class="-me-1 !text-ink-gray-5 transition-opacity duration-150 hover:!text-ink-gray-8 can-hover:opacity-0 can-hover:group-hover:opacity-100 can-hover:group-focus-within:opacity-100"
              @click="copyText(order.phone, __('Phone'))"
            />
          </Tooltip>
        </div>
      </section>

      <!-- //// Neoffice — an order collected in store goes nowhere: the place, its hours, and who comes (upstream's section is never reached) -->
      <PickupPlace v-if="order.pickup" :pickup="order.pickup" :customer="order.customer" />
      <section v-else-if="order.is_store_pickup" class="min-w-0 px-4 py-4" :aria-label="__('Pick up from')">
        <p class="text-sm text-ink-gray-6">{{ __('Pick up from') }}</p>
        <p v-if="order.pickup_store" class="mt-2 break-words text-p-sm text-ink-gray-8">
          <span class="block font-medium text-ink-gray-9">{{ order.pickup_store.title }}</span>
          <span v-for="(line, index) in order.pickup_store.lines" :key="index" class="block">{{ line }}</span>
        </p>
        <p v-else class="mt-2 text-p-sm text-ink-gray-6">{{ __('No pickup location on file.') }}</p>
      </section>

      <!-- //// Neoffice — a service or a course ships nothing, yet has an address: upstream hides it -->
      <section v-else-if="order.needs_shipping || addressLines.length" class="min-w-0 px-4 py-4" :aria-label="order.needs_shipping ? __('Ship to') : __('Address')">
        <p class="text-sm text-ink-gray-6">{{ order.needs_shipping ? __('Ship to') : __('Address') }}</p>
        <div v-if="addressLines.length" class="mt-2 flex items-start gap-2">
          <p class="min-w-0 flex-1 break-words pt-1 text-p-sm text-ink-gray-8">
            <!-- //// Neoffice — sent to somebody else: their name first -->
            <span v-if="order.recipient" class="block font-medium">{{ order.recipient }}</span>
            <span v-for="(line, index) in addressLines" :key="index" class="block">{{ line }}</span>
          </p>
          <Tooltip :text="__('Copy address')">
            <Button
              variant="ghost"
              size="sm"
              icon="lucide-copy"
              :label="__('Copy address')"
              class="-me-1 !text-ink-gray-5 hover:!text-ink-gray-8"
              @click="copyFullAddress"
            />
          </Tooltip>
        </div>
        <p v-else class="mt-2 text-p-sm text-ink-gray-6">{{ __('No shipping address on file.') }}</p>
      </section>

      <section v-if="order.tags?.length" class="min-w-0 px-4 py-4" :aria-label="__('Tags')">
        <p class="text-sm text-ink-gray-6">{{ __('Tags') }}</p>
        <div class="mt-2 flex flex-wrap gap-1.5">
          <Badge v-for="tag in order.tags" :key="tag" :label="tag" variant="subtle" />
        </div>
      </section>
    </div>
  </div>
</template>
