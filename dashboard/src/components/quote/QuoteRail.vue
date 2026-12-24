<script setup>
import { computed } from 'vue'
import { Badge } from 'frappe-ui' // //// Neoffice — with fileSize, see the blocks marked below
import { longDate } from '../../data/format'
import { fileSize } from '../../data/importMapping'
import { __ } from '../../data/translation'
import { customerRoute, orderRoute } from '../../ia/routes'

const props = defineProps({
  quote: { type: Object, required: true },
  stacked: { type: Boolean, default: false },
})

//// Neoffice — the person, under the company they asked for; upstream reads the customer's name alone.
const personName = computed(() => {
  const { buyer, company_name, customer_name } = props.quote
  const title = buyer?.lead ? buyer.company || buyer.name : company_name
  return [buyer?.name, customer_name].find((name) => name && name !== title) ?? ''
})

const sameAddress = computed(() => {
  const ship = props.quote.shipping_address
  const bill = props.quote.billing_address
  if (!ship || !bill) return false
  return ship.name === bill.name || ship.lines?.join(', ') === bill.lines?.join(', ')
})

//// Neoffice — where the request was made (b2b/quote_requests.py SOURCES), and in which shop.
const SOURCE_LABELS = {
  Cart: __('Cart', null, 'Where a request comes from'),
  Product: __('Product page', null, 'Where a request comes from'),
  'Sold Out Product': __('Sold-out product', null, 'Where a request comes from'),
}
const cameFrom = computed(() =>
  [SOURCE_LABELS[props.quote.source], props.quote.shop].filter(Boolean).join(', '),
)
</script>

<template>
  <div
    class="divide-y divide-outline-gray-1"
    :class="{ 'sm:grid sm:grid-cols-2 sm:divide-x sm:divide-y-0': stacked }"
  >
    <div class="min-w-0 divide-y divide-outline-gray-1">
      <section class="px-4 py-4">
        <!-- //// Neoffice — a request may come from somebody who is not a customer yet: no page to open, their name, e-mail and phone here (quote_party.describe_buyer). -->
        <div class="flex items-center justify-between gap-2">
          <p class="text-sm text-ink-gray-6">{{ __('Buyer') }}</p>
          <Badge v-if="quote.buyer?.is_new" :label="__('New contact')" theme="blue" variant="subtle" />
        </div>
        <p v-if="quote.buyer?.lead" class="mt-1 text-base font-medium text-ink-gray-9 [overflow-wrap:anywhere]" dir="auto">
          {{ quote.buyer.company || quote.buyer.name }}
        </p>
        <!-- //// Neoffice — v-else: a request of somebody who is not a customer has no page to open -->
        <router-link
          v-else
          :to="customerRoute(quote.customer)"
          class="mt-1 inline-flex max-w-full items-center gap-1 text-base font-medium text-ink-gray-9 underline decoration-outline-gray-3 underline-offset-2 hover:decoration-ink-gray-8"
        >
          <span class="truncate">{{ quote.company_name }}</span>
          <span class="lucide-arrow-right size-3.5 shrink-0 text-ink-gray-5 rtl:rotate-180" aria-hidden="true" />
        </router-link>
        <p v-if="personName" class="mt-0.5 truncate text-sm text-ink-gray-7" dir="auto">{{ personName }}</p>
        <!-- //// Neoffice — upstream: the e-mail alone, not a link -->
        <a
          v-if="quote.contact_email"
          :href="`mailto:${quote.contact_email}`"
          class="mt-2 flex min-w-0 items-center gap-2 text-sm text-ink-gray-7 hover:text-ink-gray-9"
        >
          <span class="lucide-mail size-4 shrink-0" aria-hidden="true" />
          <span class="truncate">{{ quote.contact_email }}</span>
        </a>
        <a
          v-if="quote.buyer?.phone"
          :href="`tel:${quote.buyer.phone.replace(/[^+\d]/g, '')}`"
          class="mt-1.5 flex min-w-0 items-center gap-2 text-sm text-ink-gray-7 hover:text-ink-gray-9"
        >
          <span class="lucide-phone size-4 shrink-0" aria-hidden="true" />
          <span dir="ltr">{{ quote.buyer.phone }}</span>
        </a>
      </section>

      <!-- //// Neoffice — the lead of who is not a customer yet, or the customer whose address was typed. -->
      <section v-if="quote.buyer?.known_customer" class="px-4 py-4">
        <p class="text-sm text-ink-gray-6">{{ __('Already a customer') }}</p>
        <router-link
          :to="customerRoute(quote.buyer.known_customer.name)"
          class="mt-1 inline-flex max-w-full items-center gap-1 text-sm font-medium text-ink-gray-9 underline decoration-outline-gray-3 underline-offset-2 hover:decoration-ink-gray-8"
        >
          <span class="truncate">{{ quote.buyer.known_customer.title }}</span>
          <span class="lucide-arrow-right size-3.5 shrink-0 text-ink-gray-5 rtl:rotate-180" aria-hidden="true" />
        </router-link>
        <p class="mt-1 text-sm text-ink-gray-6">{{ __('The request was made with their email address, without signing in.') }}</p>
      </section>
      <section v-else-if="quote.buyer?.lead" class="px-4 py-4">
        <p class="text-sm text-ink-gray-6">{{ __('Lead in the CRM') }}</p>
        <a
          v-if="quote.buyer.lead.link"
          :href="quote.buyer.lead.link"
          class="mt-1 inline-flex max-w-full items-center gap-1 text-sm font-medium text-ink-gray-9 underline decoration-outline-gray-3 underline-offset-2 hover:decoration-ink-gray-8"
        >
          <span class="truncate">{{ quote.buyer.lead.title }}</span>
          <span class="lucide-arrow-right size-3.5 shrink-0 text-ink-gray-5 rtl:rotate-180" aria-hidden="true" />
        </a>
        <p v-else class="mt-1 text-sm font-medium text-ink-gray-9">{{ quote.buyer.lead.title }}</p>
        <p class="mt-1 text-sm text-ink-gray-6">{{ __('Becomes a customer when they accept the quote.') }}</p>
      </section>

      <!-- //// Neoffice — `attachments`: the file sent with the request -->
      <section v-if="quote.buyer_note || quote.attachments?.length" class="px-4 py-4">
        <p class="text-sm text-ink-gray-6">{{ quote.buyer_note ? __('Buyer note') : __('Buyer file') }}</p>
        <p v-if="quote.buyer_note" class="mt-1 whitespace-pre-line text-sm text-ink-gray-8 [overflow-wrap:anywhere]" dir="auto">{{ quote.buyer_note }}</p>
        <a
          v-for="file in quote.attachments ?? []"
          :key="file.url"
          :href="file.url"
          :download="file.name"
          class="mt-3 flex items-center gap-3 rounded-4 border border-outline-gray-2 px-3 py-2.5 hover:border-outline-gray-3 hover:bg-surface-gray-1"
        >
          <span class="lucide-file-text size-4.5 shrink-0 text-ink-gray-7" aria-hidden="true" />
          <span class="min-w-0 flex-1">
            <span class="block truncate text-sm font-medium text-ink-gray-9">{{ file.name }}</span>
            <span class="block text-xs text-ink-gray-6">{{ fileSize(file.size) }}</span>
          </span>
          <span class="lucide-download size-4 shrink-0 text-ink-gray-6" aria-hidden="true" />
        </a>
      </section>

      <section class="space-y-2 px-4 py-4">
        <p class="text-sm text-ink-gray-6">{{ __('Details') }}</p>
        <dl class="space-y-1.5 text-sm">
          <div class="flex justify-between gap-2">
            <dt class="text-ink-gray-6">{{ __('Requested') }}</dt>
            <dd class="text-ink-gray-8 tabular-nums">{{ longDate(quote.date) }}</dd>
          </div>
          <div v-if="quote.valid_till && quote.status !== 'Requested'" class="flex justify-between gap-2">
            <dt class="text-ink-gray-6">{{ __('Valid until') }}</dt>
            <dd class="text-ink-gray-8 tabular-nums">{{ longDate(quote.valid_till) }}</dd>
          </div>
          <div v-if="quote.needed_by" class="flex justify-between gap-2">
            <dt class="text-ink-gray-6">{{ __('Needed by') }}</dt>
            <dd class="text-ink-gray-8 tabular-nums">{{ longDate(quote.needed_by) }}</dd>
          </div>
          <div v-if="quote.po_no" class="flex justify-between gap-2">
            <dt class="text-ink-gray-6">{{ __('PO number') }}</dt>
            <dd class="text-ink-gray-8">{{ quote.po_no }}</dd>
          </div>
          <!-- //// Neoffice — the page and the shop the request came from -->
          <div v-if="cameFrom" class="flex justify-between gap-2">
            <dt class="shrink-0 text-ink-gray-6">{{ __('Came from') }}</dt>
            <dd class="text-end text-ink-gray-8">{{ cameFrom }}</dd>
          </div>
          <div v-if="quote.sales_order" class="flex justify-between gap-2">
            <!-- //// Neoffice — the context: alone, « Order » is the sort order of another app. -->
            <dt class="text-ink-gray-6">{{ __('Order', null, 'A customer order') }}</dt>
            <dd>
              <router-link
                :to="orderRoute(quote.sales_order)"
                class="font-medium text-ink-gray-9 underline decoration-outline-gray-3 underline-offset-2 hover:decoration-ink-gray-8"
              >
                {{ quote.sales_order }}
              </router-link>
            </dd>
          </div>
        </dl>
      </section>
    </div>

    <div class="min-w-0 divide-y divide-outline-gray-1">
      <section class="space-y-3 px-4 py-4">
        <template v-if="sameAddress">
          <div>
            <p class="text-sm text-ink-gray-6">{{ __('Delivery and billing address') }}</p>
            <p class="mt-1 text-sm text-ink-gray-8">{{ quote.shipping_address.lines.join(', ') }}</p>
          </div>
        </template>
        <template v-else>
          <div>
            <p class="text-sm text-ink-gray-6">{{ __('Delivery address') }}</p>
            <p v-if="quote.shipping_address" class="mt-1 text-sm text-ink-gray-8">
              {{ quote.shipping_address.lines.join(', ') }}
            </p>
            <p v-else class="mt-1 text-sm text-ink-gray-5">{{ __('Not set yet') }}</p>
            <!-- //// Neoffice — the buyer gives it when they accept: the delivery typed until then is the one for this country (b2b/quotes.get_quoted_country). -->
            <p v-if="quote.delivery_country" class="mt-1 text-sm text-ink-gray-6">
              {{ __('The delivery is priced for {0}.', [__(quote.delivery_country)]) }}
            </p>
          </div>

          <div class="border-t border-outline-gray-1 pt-3">
            <p class="text-sm text-ink-gray-6">{{ __('Billing address') }}</p>
            <p v-if="quote.billing_address" class="mt-1 text-sm text-ink-gray-8">
              {{ quote.billing_address.lines.join(', ') }}
            </p>
            <p v-else class="mt-1 text-sm text-ink-gray-5">{{ __('Not set yet') }}</p>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>
