<!-- //// Neoffice — added file (no upstream equivalent). When a pickup place is open, how long an order takes to prepare
     there, and what its buyers must know. The hours are Neoffice's, or this place's own; the closures always follow Neoffice. -->
<script setup>
import { computed } from 'vue'
import { Button, FormLabel, Select, Textarea } from 'frappe-ui'
import { count } from '../../data/format'
import { __ } from '../../data/translation'
import { addPeriod, periodsOf, removePeriod, setPeriod } from './pickupTimes'

const props = defineProps({
  // settings.get_locations: business_week, has_business_hours, can_open_business_hours, weekdays, delays
  choices: { type: Object, required: true },
})
// { delay, instructions, own_hours, hours: [{ weekday, opens, closes }] }
const values = defineModel('values', { type: Object, required: true })

const INSTRUCTIONS_MAX = 500
const set = (change) => (values.value = { ...values.value, ...change })
const week = computed(() => props.choices.business_week.map((row) => `${row.days} ${row.text}`).join(', '))
const delays = computed(() => props.choices.delays.map(({ value, label }) => ({ value: String(value), label })))
const days = computed(() => props.choices.weekdays.map((day) => ({ ...day, periods: periodsOf(values.value.hours, day.value) })))
</script>

<template>
  <div class="flex flex-col gap-4">
    <div v-if="choices.has_business_hours">
      <div class="mb-1.5 flex items-center justify-between gap-2">
        <span id="pickup-hours" class="text-base text-ink-gray-7">{{ __('Opening hours') }}</span>
        <a v-if="choices.can_open_business_hours" class="neo-help inline-flex items-center gap-1 hover:underline" href="/app/opening-hours-settings" target="_blank" rel="noopener">
          {{ __('Change them in Neoffice') }}<span class="lucide-arrow-up-right size-3.5" aria-hidden="true" />
        </a>
      </div>
      <div class="neo-picks" role="radiogroup" aria-labelledby="pickup-hours">
        <label class="neo-pick !items-start">
          <input type="radio" name="pickup-hours" :checked="!values.own_hours" @change="set({ own_hours: false })" />
          <span class="min-w-0 flex-1">
            <span class="neo-pick__name">{{ __("Neoffice's hours") }}</span>
            <span class="neo-line__meta block">
              {{ week ? `${week}. ${__('The closures follow.')}` : __('No hours are entered in Neoffice yet: nothing is announced to the buyers.') }}
            </span>
          </span>
        </label>
        <label class="neo-pick !items-start">
          <input type="radio" name="pickup-hours" :checked="values.own_hours" @change="set({ own_hours: true })" />
          <span class="min-w-0 flex-1">
            <span class="neo-pick__name">{{ __('Other hours for this place') }}</span>
            <span v-if="values.own_hours" class="neo-line__meta block">{{ __('The closures of Neoffice hold here too.') }}</span>
          </span>
        </label>
      </div>

      <ul v-if="values.own_hours" class="m-0 mt-2 list-none divide-y divide-outline-gray-1 rounded-5 border border-outline-gray-2 p-0">
        <li v-for="day in days" :key="day.value" class="flex flex-wrap items-start gap-x-3 gap-y-2 px-3.5 py-2">
          <span class="w-24 shrink-0 py-1.5 text-base text-ink-gray-8">{{ day.label }}</span>
          <div class="flex min-w-0 flex-1 flex-col gap-1.5">
            <p v-if="!day.periods.length" class="m-0 py-1.5 text-base text-ink-gray-5">{{ __('Closed', null, 'Opening hours') }}</p>
            <div v-for="(period, index) in day.periods" :key="index" class="flex items-center gap-2">
              <input
                class="neo-time"
                type="time"
                required
                :value="period.opens"
                :aria-label="__('{0}: opens at', [day.label])"
                @input="set({ hours: setPeriod(values.hours, day.value, index, { opens: $event.target.value }) })"
              />
              <span class="text-ink-gray-5" aria-hidden="true">–</span>
              <input
                class="neo-time"
                type="time"
                required
                :value="period.closes"
                :aria-label="__('{0}: closes at', [day.label])"
                @input="set({ hours: setPeriod(values.hours, day.value, index, { closes: $event.target.value }) })"
              />
              <Button
                variant="ghost"
                icon="lucide-x"
                :label="__('{0}: remove these hours', [day.label])"
                @click="set({ hours: removePeriod(values.hours, day.value, index) })"
              />
            </div>
          </div>
          <Button
            v-if="day.periods.length < 3"
            variant="ghost"
            icon="lucide-plus"
            :label="__('{0}: add hours', [day.label])"
            @click="set({ hours: addPeriod(values.hours, day.value) })"
          />
        </li>
      </ul>
    </div>

    <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
      <Select
        :model-value="String(values.delay)"
        :label="__('Time to prepare an order')"
        :options="delays"
        @update:model-value="set({ delay: Number($event) })"
      />
    </div>

    <div>
      <FormLabel for="pickup-instructions" :label="__('Instructions for the customer')" />
      <Textarea
        id="pickup-instructions"
        class="mt-1.5"
        :rows="2"
        :maxlength="INSTRUCTIONS_MAX"
        :model-value="values.instructions"
        :placeholder="__('Which door, which floor, where to park')"
        @update:model-value="set({ instructions: $event })"
      />
      <p class="neo-help mt-1.5">{{ __('Written in the e-mail « Your order is ready » and on the page of the order.') }}</p>
    </div>
  </div>
</template>
