<!-- //// Neoffice — added file (no upstream equivalent). A refusal says why: the buyer reads these words in the e-mail. -->
<script setup>
import { ref, watch } from 'vue'
import { Textarea } from 'frappe-ui'
import FormDialog from '../FormDialog.vue'
import { __ } from '../../data/translation'

const props = defineProps({
  person: { type: String, default: '' },
  loading: { type: Boolean, default: false },
})
const open = defineModel('open', { type: Boolean, default: false })
const emit = defineEmits(['refuse'])
const word = ref('')

watch(open, (isOpen) => isOpen && (word.value = ''))
</script>

<template>
  <FormDialog
    v-model:open="open"
    size="md"
    :title="__('Refuse the return')"
    :description="__('{0} receives your answer by e-mail.', [props.person])"
    :primary-label="__('Refuse the return')"
    :loading="loading"
    :dirty="Boolean(word.trim())"
    @submit="emit('refuse', word.trim())"
  >
    <Textarea v-model="word" :label="__('Your answer')" :placeholder="__('The item was used.')" :rows="4" maxlength="1000" />
  </FormDialog>
</template>
