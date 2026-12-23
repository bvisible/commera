<!-- //// Neoffice — added file (no upstream equivalent).
     What can be done with a question. At the foot of the column that says what it is about; on a phone, right under the answer. -->
<script setup>
import { Button } from 'frappe-ui'

defineProps({
  question: { type: Object, required: true },
  isWritten: { type: Boolean, required: true },
  busy: { type: String, default: '' },
})
defineEmits(['send', 'done', 'release', 'ticket'])
</script>

<template>
  <div class="flex flex-col gap-2">
    <Button v-if="question.held_for" variant="solid" theme="gray" size="md" :label="__('A person wrote it')" :loading="busy === 'release_question'" @click="$emit('release')" />
    <Button v-if="question.can_answer" variant="solid" theme="gray" size="md" :label="__('Send the answer')" :loading="busy === 'answer_question'" :disabled="!isWritten" @click="$emit('send')" />
    <Button
      v-else-if="question.tab === 'to_answer' && !question.ticket"
      variant="solid"
      theme="gray"
      size="md"
      :label="__('I called back')"
      :loading="busy === 'close_question'"
      @click="$emit('done')"
    />
    <Button v-if="question.can_make_ticket" variant="outline" size="md" :label="__('Make it a ticket')" :loading="busy === 'make_ticket'" @click="$emit('ticket')" />
  </div>
</template>
