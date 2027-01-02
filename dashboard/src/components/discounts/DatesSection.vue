<script setup>
import { computed } from 'vue'
import { DatePicker } from 'frappe-ui'
import { DAY_FORMAT } from '../../data/neoGiftCards.js' //// Neoffice
import FormSection from '../FormSection.vue'
import OptionalFieldButton from './OptionalFieldButton.vue'
import Reveal from './Reveal.vue'

const discount = defineModel('discount', { type: Object, required: true })
defineProps({ errors: { type: Object, default: () => ({}) } })

const DATE_FORMAT = DAY_FORMAT //// Neoffice — the day first: upstream's read « janv. 2, 2027 »

// null is no end date; an empty string is one asked for and not picked yet, which a save points out.
const showsEnd = computed({
  get: () => discount.value.ends_on != null,
  set: (shows) => (discount.value.ends_on = shows ? '' : null),
})
</script>

<template>
  <FormSection id="discount-dates" :title="__('Active dates')">
    <template #actions>
      <OptionalFieldButton v-model:open="showsEnd" :add-label="__('Add end date')" :remove-label="__('Remove end date')" />
    </template>
    <div class="grid gap-x-4 sm:grid-cols-2">
      <DatePicker v-model="discount.starts_on" :format="DATE_FORMAT" :label="__('Starts on')" />
      <Reveal :open="showsEnd" gap="column" focus>
        <DatePicker
          :model-value="discount.ends_on ?? ''"
          :format="DATE_FORMAT"
          :min="discount.starts_on || undefined"
          :label="__('Ends on')"
          :placeholder="__('Pick a date')"
          :error="errors.ends_on"
          @update:model-value="(date) => (discount.ends_on = date || '')"
        />
      </Reveal>
    </div>
  </FormSection>
</template>
