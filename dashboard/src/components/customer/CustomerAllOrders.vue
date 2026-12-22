<!-- //// Neoffice — added file (no upstream equivalent).
     The Orders tab's list: their newest orders, read when the tab opens. The rest is one click away in the Orders list. -->
<script setup>
import { computed } from 'vue'
import { Button, Skeleton } from 'frappe-ui'
import CustomerOrders from './CustomerOrders.vue'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { __ } from '../../data/translation'

const SHOWN = 20

const props = defineProps({
  customerId: { type: String, required: true },
  // Their newest orders as the page already reads them, which also say where each came from.
  recent: { type: Array, default: () => [] },
})

const condition = computed(() => JSON.stringify([['customer', '=', props.customerId]]))
const request = useAdminRead('orders.get_orders', {
  params: () => ({ conditions: condition.value, page_length: SHOWN }),
  refetch: true,
  quiet: true,
})
const orders = computed(() => {
  const known = new Map(props.recent.map((order) => [order.name, order]))
  return request.data?.orders.map((order) => ({ ...order, ...known.get(order.name) }))
})
const total = computed(() => request.data?.total ?? 0)
</script>

<template>
  <section class="neo-card">
    <h2 class="neo-card__title">{{ __('Their orders') }}</h2>
    <p v-if="request.error && !orders" class="neo-note m-0">
      <span class="min-w-0 flex-1">{{ errorMessage(request.error) }}</span>
      <Button variant="ghost" :label="__('Try again')" @click="request.reload()" />
    </p>
    <div v-else-if="!orders" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 5" :key="row" class="h-8 w-full rounded-4" />
    </div>
    <template v-else>
      <CustomerOrders :orders="orders" />
      <RouterLink v-if="total > orders.length" class="neo-textlink mt-3 inline-block" :to="{ path: '/orders', query: { filters: condition } }">
        {{ __('See their {0} orders', [total]) }} →
      </RouterLink>
    </template>
  </section>
</template>
