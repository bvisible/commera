<!-- //// Neoffice — added file (no upstream equivalent).
     Before the takeover: each delivery that costs nothing is either sent or collected in store. The ERP does not say which, so the
     merchant does, and no parcel is announced to a buyer who comes for the order. -->
<script setup>
import { Select } from 'frappe-ui'
import { addressOf, collectionChoices } from '../../data/collection'
import { __ } from '../../data/translation'

const props = defineProps({
  questions: { type: Array, required: true },
  choices: { type: Object, required: true },
})
const emit = defineEmits(['choose'])
</script>

<template>
  <section>
    <h3 class="neo-eyebrow neo-section">{{ __('Sent, or collected in store?') }}</h3>
    <p class="neo-help m-0">
      {{ __('These deliveries cost nothing. If the buyers come for their order, choose the place: the shop then says so at checkout and by email.') }}
    </p>
    <div v-for="question in props.questions" :key="question.rule" class="mt-4">
      <Select
        variant="outline"
        class="w-full"
        :label="question.title"
        :description="question.text || undefined"
        :placeholder="__('Choose')"
        :options="collectionChoices(question.places)"
        :model-value="props.choices[question.rule] ?? null"
        @update:model-value="emit('choose', question.rule, $event)"
      />
      <p v-if="props.choices[question.rule]" class="neo-help mt-2">{{ addressOf(question.places, props.choices[question.rule]) }}</p>
    </div>
  </section>
</template>
