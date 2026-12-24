<!-- //// Neoffice — added file (no upstream equivalent).
     What wholesale changes for this customer (design boards 08 and 10): their group, their prices, how they pay. It takes the
     place of upstream's CustomerB2BCard, whose file stays as it is. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, Skeleton, toast } from 'frappe-ui'
import CustomerGroup from './CustomerGroup.vue'
import CustomerWholesaleDrawer from './CustomerWholesaleDrawer.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count, longDate, moneyIn } from '../../data/format'
import { __ } from '../../data/translation'
import { openSettings } from '../../ia/settings'
import { askConfirm } from '../../utils/confirmDialog'

const props = defineProps({ customer: { type: Object, required: true } })
const emit = defineEmits(['changed', 'group-saved', 'orders'])

const request = useAdminRead('b2b.get_customer_b2b', { params: () => ({ customer: props.customer.id }), refetch: true, quiet: true })
const saveAction = useAdminAction('b2b.save_customer_b2b')
const saving = ref('')
const isDrawerOpen = ref(false)

const account = computed(() => request.data)
const status = computed(() => account.value?.b2b_status ?? '')
const isApproved = computed(() => status.value === 'Approved')
const isPending = computed(() => status.value === 'Pending')
// The parts below come with a newer server: until it answers them, their lines are not drawn.
const firstOrder = computed(() => account.value?.first_order)
const paysFirst = computed(() => isApproved.value && firstOrder.value?.rule === 'transfer_first' && !firstOrder.value.on_account)

const pill = computed(() => {
  if (isPending.value) return ['warn', __('Request waiting')]
  if (paysFirst.value) return ['info', __('Transfer first')]
  if (isApproved.value) return ['success', __('Approved', null, 'A wholesale customer')]
  return ['muted', status.value === 'Rejected' ? __('Declined') : __('Not a reseller')]
})

const FROM = {
  customer: __('set for this customer'),
  group: __("their group's"),
  shop: __("the shop's"),
  default: __('the default one'),
}
const prices = computed(() => {
  const { price_list_effective: effective, price_list: own, default_price_list: fallback } = account.value
  if (effective !== undefined) return effective && { name: effective.name, from: FROM[effective.from] }
  if (own) return { name: own, from: FROM.customer }
  return fallback ? { name: fallback, from: FROM.default } : null
})

// What this customer's list leaves unpriced is what they cannot order.
const gap = useAdminRead('b2b.get_wholesale_price_gap', {
  params: () => ({ price_list: (account.value && prices.value?.name) || '' }),
  refetch: true,
  quiet: true,
})

function creditOf({ owed, limit, currency }) {
  const money = (amount) => moneyIn(amount, currency)
  return limit == null ? [money(owed), __('no limit')] : [`${money(owed)} / ${count(limit)}`, owed >= limit ? __('limit reached') : '']
}
function firstOrderOf({ rule, paid_on: paidOn, on_account: onAccount }) {
  if (paidOn) return [__('Paid on {0}', [longDate(paidOn)]), onAccount ? __('on an invoice since') : '']
  if (rule === 'transfer_first') return [__('By bank transfer'), __('then on an invoice, by itself')]
  return [__('On an invoice'), '']
}
const rows = computed(() => {
  const { group, shop, payments, payment_label: terms, deliveries, first_order: first, credit } = account.value
  return [
    [__('Group'), group ?? props.customer.customer_group, shop],
    [__('Price list'), prices.value?.name ?? __('Public price'), prices.value?.from],
    payments?.length && [__('Payments'), payments.join(', '), terms],
    deliveries?.length && [__('Deliveries'), deliveries.join(', ')],
    first && [__('1st order'), ...firstOrderOf(first)],
    credit && [__('Owed / credit limit'), ...creditOf(credit)],
  ].filter((row) => row && row[1])
})

async function save(key, patch, done) {
  saving.value = key
  try {
    if (await saveAction.submit({ customer: props.customer.id, ...patch })) {
      await request.reload()
      emit('changed')
      toast.success(done)
    }
  } catch {
    // useAdminAction has already said why.
  } finally {
    saving.value = ''
  }
}

const approve = () => save('approve', { b2b_status: 'Approved' }, __('Wholesale access given'))

async function refuse() {
  const question = isApproved.value
    ? {
        title: __('Remove wholesale access?'),
        message: account.value.price_list
          ? __('They lose the price list {0}, in the shop and at the desk. Past orders stay the same.', [account.value.price_list])
          : __('They return to retail prices. Past orders stay the same.'),
        confirmLabel: __('Remove access'),
        cancelLabel: __('Keep access'),
      }
    : {
        title: __('Decline this request?'),
        message: __('They stay on retail prices and can apply again.'),
        confirmLabel: __('Decline'),
        cancelLabel: __('Cancel'),
      }
  if (!(await askConfirm(question))) return
  save('refuse', { b2b_status: 'Rejected' }, isApproved.value ? __('Wholesale access removed') : __('Request declined'))
}

async function saved(group) {
  if (group !== undefined) emit('group-saved', group)
  await request.reload()
  emit('changed')
}
async function groupSaved(group) {
  emit('group-saved', group)
  await request.reload()
}
</script>

<template>
  <section v-if="request.error?.type !== 'PermissionError'" class="neo-card" :aria-label="__('Wholesale')">
    <div class="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
      <h2 class="neo-card__title !m-0">{{ __('Wholesale') }}</h2>
      <span v-if="account" class="neo-pill" :class="`neo-pill--${pill[0]}`">{{ pill[1] }}</span>
    </div>

    <p v-if="request.error && !account" class="neo-note m-0">
      <span class="min-w-0 flex-1">{{ errorMessage(request.error) }}</span>
      <Button variant="ghost" :label="__('Try again')" @click="request.reload()" />
    </p>
    <div v-else-if="!account" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 4" :key="row" class="h-6 w-full rounded-4" />
    </div>

    <template v-else-if="isApproved">
      <p v-if="paysFirst" class="neo-note m-0 mb-2">
        <span>{{ __('They pay their first order by bank transfer. Once it is paid, they move to an invoice by themselves.') }}</span>
      </p>
      <dl class="neo-facts">
        <div v-for="[label, value, note] in rows" :key="label" class="neo-facts__row">
          <dt>{{ label }}</dt>
          <dd><strong>{{ value }}</strong><span v-if="note">{{ note }}</span></dd>
        </div>
      </dl>
      <p v-if="gap.data?.unpriced" class="neo-help mb-0 mt-2 !text-ink-amber-7">
        {{ __('{0} of {1} products have no price on this list: wholesale buyers see “Price on request” and cannot order them.', [gap.data.unpriced, gap.data.total]) }}
      </p>
      <div class="mt-3 flex flex-wrap items-center gap-2">
        <Button variant="outline" :label="__('Edit')" :disabled="Boolean(saving)" @click="isDrawerOpen = true" />
        <Button v-if="paysFirst && customer.orders" variant="outline" :label="__('See their orders')" @click="emit('orders')" />
        <Button variant="ghost" :label="__('Remove access')" :loading="saving === 'refuse'" @click="refuse" />
      </div>
    </template>

    <template v-else-if="isPending">
      <strong v-if="account.company_name" class="block break-words" dir="auto">{{ account.company_name }}</strong>
      <p v-if="account.notes" class="neo-note m-0 mt-2 whitespace-pre-line" dir="auto">{{ account.notes }}</p>
      <template v-if="customer.customer_group !== undefined">
        <p class="neo-help mb-1.5 mt-3">{{ __('Group') }}</p>
        <CustomerGroup :customer="customer" @saved="groupSaved" />
      </template>
      <p v-if="prices" class="neo-help mb-0 mt-1.5">{{ prices.name }} · {{ prices.from }}</p>
      <template v-else>
        <p class="neo-help mb-0 mt-1.5">
          {{ __('No wholesale price applies to them yet. Choose the price list that holds your wholesale prices.') }}
        </p>
        <button v-if="!account.default_price_list" type="button" class="neo-textlink mt-1" @click="openSettings('wholesale')">
          {{ __('Or set one for all resellers, in Settings') }} →
        </button>
      </template>
      <div class="mt-3 flex flex-wrap items-center gap-2">
        <Button v-if="prices" variant="solid" theme="gray" :label="__('Approve')" :loading="saving === 'approve'" @click="approve" />
        <Button v-else variant="solid" theme="gray" :label="__('Choose a price list')" @click="isDrawerOpen = true" />
        <Button variant="ghost" :label="__('Decline')" :loading="saving === 'refuse'" @click="refuse" />
      </div>
    </template>

    <template v-else>
      <p v-if="prices" class="m-0 text-base">{{ prices.name }} · {{ prices.from }}</p>
      <p v-else class="m-0 text-base">{{ __('Buys at the public price.') }}</p>
      <p class="neo-help mb-0 mt-1">
        {{ status === 'Rejected' ? __('Their request was declined. You can still give access.') : __('They have asked for nothing.') }}
      </p>
      <div class="mt-3">
        <Button variant="outline" :label="__('Give wholesale access')" @click="isDrawerOpen = true" />
      </div>
    </template>

    <CustomerWholesaleDrawer
      v-if="isDrawerOpen"
      v-model:open="isDrawerOpen"
      :customer="customer"
      :account="account"
      :prices="isPending ? undefined : prices?.name"
      @saved="saved"
    />
  </section>
</template>
