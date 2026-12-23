<script setup>
import { Button, TextInput } from 'frappe-ui'
import { __ } from '../../data/translation'

defineProps({
  field: { type: String, required: true },
  label: { type: String, required: true },
  value: { type: String, default: '' },
  feedback: { type: Object, default: null },
  hint: { type: String, default: '' }, //// Neoffice — what the shop shows while the field is empty
})
defineEmits(['edit', 'commit', 'revert'])
</script>

<template>
  <div class="w-full sm:w-72">
    <TextInput
      :model-value="value"
      :aria-label="label"
      :aria-invalid="!!feedback?.error"
      :aria-describedby="'hint-' + field"
      :type="field === 'contact_email' ? 'email' : 'text'"
      @update:model-value="$emit('edit', $event)"
      @blur="$emit('commit', $event)"
    />
    <div :id="'hint-' + field" role="status" class="text-sm text-ink-gray-6">
      <div v-if="feedback?.error" class="mt-1 flex items-center gap-2 text-ink-red-4">
        {{ feedback.error }}
        <!-- //// Neoffice — the context: alone, the word is another app's. -->
        <Button :label="__('Revert', null, 'Put back what was there')" @click="$emit('revert')" />
      </div>
      <span v-else-if="feedback?.status">{{ feedback.status }}</span>
      <!-- //// Neoffice — see `hint` -->
      <p v-else-if="hint" class="m-0 mt-1 text-p-sm text-ink-gray-6 [overflow-wrap:anywhere]">{{ hint }}</p>
    </div>
  </div>
</template>
