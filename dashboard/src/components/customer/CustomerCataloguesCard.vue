<!-- //// Neoffice — added file (no upstream equivalent).
     The catalogues this reseller makes of the shop's products: how many, what is open, and the cut. Never their prices. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Skeleton } from 'frappe-ui'
import CustomerCataloguesDrawer from './CustomerCataloguesDrawer.vue'
import { useAdminRead } from '../../data/api'
import { b2bEnabled } from '../../data/boot'
import { errorMessage } from '../../data/errors'
import { count, longDate } from '../../data/format'
import { __ } from '../../data/translation'
import { sayCatalogues, sayFeeds, useCustomerCatalogues } from '../../data/useCustomerCatalogues'

const props = defineProps({
  customerId: { type: String, required: true },
  customerName: { type: String, required: true },
})

const request = useAdminRead('reseller_catalogues.get_customer_catalogues', {
  params: () => ({ customer: props.customerId }),
  refetch: true,
  quiet: true,
})
const access = ref(null)
watch(() => request.data, (data) => data && (access.value = data))
const isListOpen = ref(false)

// Shown with wholesale on, and always for a customer who has catalogues or whose access was cut.
const isShown = computed(() => {
  if (request.error?.type === 'PermissionError') return false
  return b2bEnabled.value || Boolean(access.value?.catalogues || access.value?.feeds || access.value?.state === 'cut')
})

const { busy, cut, give, restore } = useCustomerCatalogues({
  customer: props.customerId,
  name: props.customerName,
  access: () => access.value,
  changed: (answer) => (access.value = answer),
})

const STATES = {
  open: ['neo-pill--success', () => __('Open', null, 'Access to the catalogues')],
  cut: ['neo-pill--danger', () => __('Cut', null, 'Access to the catalogues')],
  none: ['neo-pill--muted', () => __('No access')],
}
const state = computed(() => access.value?.state ?? 'none')
const pill = computed(() => STATES[state.value] ?? STATES.none)

const facts = computed(() => {
  const { by_group: byGroup, group, catalogues, last_made: made, links, opened, feeds, read } = access.value
  return [
    [__('Right', null, 'Access to the catalogues'), byGroup ? __('Group {0}', [group]) : __('Given to them alone'), ''],
    [__('Catalogues'), count(catalogues), made ? __('the last one on {0}', [longDate(made)]) : ''],
    [__('Open links'), count(links), opened],
    [__('Feeds'), count(feeds), read],
  ]
})
const kept = computed(() => {
  const { catalogues, feeds } = access.value
  return [catalogues && sayCatalogues(catalogues), feeds && sayFeeds(feeds)].filter(Boolean).join(', ')
})
</script>

<template>
  <section v-if="isShown" class="neo-card" :aria-label="__('Catalogues')">
    <div class="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
      <h2 class="neo-card__title !m-0">{{ __('Catalogues') }}</h2>
      <span v-if="access" class="neo-pill" :class="pill[0]">{{ pill[1]() }}</span>
    </div>

    <p v-if="request.error && !access" class="neo-note m-0">
      <span class="min-w-0 flex-1">{{ errorMessage(request.error) }}</span>
      <Button variant="ghost" :label="__('Try again')" @click="request.reload()" />
    </p>
    <div v-else-if="!access" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 3" :key="row" class="h-6 w-full rounded-4" />
    </div>

    <template v-else>
      <p v-if="!access.enabled" class="neo-note m-0 mb-3">
        <span class="min-w-0 flex-1">{{ __('The catalogues are closed for the whole shop: Settings, Wholesale.') }}</span>
      </p>

      <template v-if="state === 'none'">
        <p class="m-0 text-base">
          {{ access.group ? __('Their group, {0}, does not have the catalogues.', [access.group]) : __('This customer has no group.') }}
        </p>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <Button variant="outline" :label="__('Give to this customer alone')" :loading="busy === 'give'" @click="give" />
          <Button v-if="kept" variant="ghost" :label="__('See the list')" @click="isListOpen = true" />
        </div>
      </template>

      <template v-else-if="state === 'cut'">
        <p class="m-0 mb-2 text-base">
          {{ __('Their links and their feeds have not answered since {0}.', [longDate(access.cut_on)]) }}
        </p>
        <dl class="neo-facts">
          <div v-if="access.cut_by" class="neo-facts__row">
            <dt>{{ __('Cut by') }}</dt>
            <dd><strong>{{ access.cut_by }}</strong></dd>
          </div>
          <div v-if="kept" class="neo-facts__row">
            <dt>{{ __('Kept', null, 'Catalogues and feeds of a customer whose access is cut') }}</dt>
            <dd><strong>{{ kept }}</strong><span>{{ __('they open again with the access') }}</span></dd>
          </div>
        </dl>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <Button variant="outline" :label="__('Give the access back')" :loading="busy === 'restore'" @click="restore" />
        </div>
      </template>

      <template v-else>
        <dl class="neo-facts">
          <div v-for="[label, value, note] in facts" :key="label" class="neo-facts__row">
            <dt>{{ label }}</dt>
            <dd><strong>{{ value }}</strong><span v-if="note">{{ note }}</span></dd>
          </div>
        </dl>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <Button v-if="kept" variant="outline" :label="__('See the list')" @click="isListOpen = true" />
          <Button variant="ghost" theme="red" :label="__('Cut the access')" :loading="busy === 'cut'" @click="cut" />
        </div>
      </template>
    </template>

    <CustomerCataloguesDrawer
      v-if="isListOpen"
      v-model:open="isListOpen"
      :customer-id="customerId"
      :customer-name="customerName"
      @changed="access = $event"
    />
  </section>
</template>
