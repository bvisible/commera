<!-- //// Neoffice — added file (no upstream equivalent).
     « Contact and address » (design board 08). The group sits here only when the shop sells to no reseller: with wholesale on,
     it is in the Wholesale card, which says what it changes. -->
<script setup>
import { Badge } from 'frappe-ui'
import CustomerContact from './CustomerContact.vue'
import CustomerGroup from './CustomerGroup.vue'
import { b2bEnabled } from '../../data/boot'
import { __ } from '../../data/translation'

defineProps({ customer: { type: Object, required: true } })
defineEmits(['group-saved'])
</script>

<template>
  <section class="neo-card neo-contact">
    <h2 class="neo-card__title">{{ __('Contact and address') }}</h2>
    <div class="mt-2 flex flex-wrap gap-x-10 gap-y-4">
      <div class="min-w-0">
        <strong class="mb-1.5 block break-words" dir="auto">{{ customer.name }}</strong>
        <CustomerContact :customer="customer" />
      </div>
      <p v-if="customer.address !== undefined" class="m-0 min-w-0 whitespace-pre-line break-words text-p-sm text-ink-gray-6">
        {{ customer.address || __('No address on file.') }}
      </p>
      <div v-if="!b2bEnabled && customer.customer_group !== undefined" class="w-full min-w-0 max-w-64">
        <p class="neo-help m-0 mb-1.5">{{ __('Customer Group') }}</p>
        <CustomerGroup :customer="customer" @saved="$emit('group-saved', $event)" />
      </div>
    </div>
    <!-- Tags are set from the desk, so a customer without any has nothing to show here. -->
    <div v-if="customer.tags?.length" class="mt-4 flex flex-wrap items-center gap-1.5">
      <span class="neo-help me-1">{{ __('Tags') }}</span>
      <Badge v-for="tag in customer.tags" :key="tag" :label="tag" variant="subtle" />
    </div>
  </section>
</template>
