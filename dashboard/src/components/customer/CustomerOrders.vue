<!-- //// Neoffice — added file (no upstream equivalent).
     A customer's orders, one line each (design board 08): number, day, where it came from, state and total. -->
<script setup>
import { computed } from 'vue'
import OrderPaymentStatus from '../order/OrderPaymentStatus.vue'
import { fullMoney, shortDate, shortDateTime, statusTheme } from '../../data/format'
import { __ } from '../../data/translation'
import { orderRoute } from '../../ia/routes'

const props = defineProps({ orders: { type: Array, required: true } })

// The column waits for an answer that names the channel: an empty one would say nothing.
const showsChannel = computed(() => props.orders.some((order) => order.channel === 'api' || order.shop))
// The colours of the state, as the dashboard's own badges give them, on the design system's pill.
const TONES = { green: 'success', orange: 'warn', amber: 'warn', yellow: 'warn', red: 'danger', blue: 'success' }
const tone = (order) => TONES[statusTheme(order.state.key)] ?? 'muted'
const isCancelled = (order) => order.state.key === 'cancelled'
// A cancelled order took no money, so "Not charged" beside its Cancelled badge says nothing new.
const showsPayment = (order) => order.payment_state && !(isCancelled(order) && order.payment_state.key === 'not_charged')
const day = (order) => (order.channel === 'api' ? shortDateTime : shortDate)(order.placed_on)
</script>

<template>
  <div class="neo-orders" :class="{ 'neo-orders--channel': showsChannel }">
    <div class="neo-orders__line neo-orders__head" aria-hidden="true">
      <span>{{ __('Order', null, 'A customer order') }}</span>
      <span>{{ __('Date') }}</span>
      <span v-if="showsChannel">{{ __('Channel', null, 'Where an order came from') }}</span>
      <span>{{ __('State', null, 'A customer order') }}</span>
      <span class="text-end">{{ __('Total') }}</span>
    </div>
    <RouterLink v-for="order in orders" :key="order.name" :to="orderRoute(order.name)" class="neo-orders__line neo-orders__row">
      <strong class="min-w-0 truncate tabular-nums">{{ order.name }}</strong>
      <span class="neo-orders__date tabular-nums text-ink-gray-6">{{ day(order) }}</span>
      <span v-if="showsChannel" class="min-w-0">
        <span v-if="order.channel === 'api'" class="neo-tag neo-tag--signal">API</span>
        <span v-else-if="order.shop" class="neo-tag neo-tag--sand max-w-full" :title="order.shop"><span class="truncate">{{ order.shop }}</span></span>
      </span>
      <span class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        <span class="neo-pill" :class="`neo-pill--${tone(order)}`">{{ order.state.label }}</span>
        <span v-if="order.remaining" class="font-medium tabular-nums text-ink-amber-7">
          {{ __('{0} still due', [fullMoney(order.remaining, order.currency)]) }}
        </span>
        <OrderPaymentStatus v-if="showsPayment(order)" :state="order.payment_state" />
      </span>
      <span class="neo-orders__total tabular-nums" :class="{ 'text-ink-gray-6 line-through': isCancelled(order) }">
        {{ fullMoney(order.total, order.currency) }}
      </span>
    </RouterLink>
  </div>
</template>
