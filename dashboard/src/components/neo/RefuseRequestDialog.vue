<!-- //// Neoffice — added file (no upstream equivalent).
     « Refuse this request? » (board d-refus): a reason that stays with the team, and the e-mail word for word as it leaves. -->
<script setup>
import { ref, watch } from 'vue'
import { Button, Switch, Textarea } from 'frappe-ui'
import DialogShell from '../DialogShell.vue'
import { __ } from '../../data/translation'

const props = defineProps({
  email: { type: String, default: '' },
  lines: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['refuse'])
const open = defineModel('open', { type: Boolean, required: true })

const reason = ref('')
const tells = ref(true)
watch(open, (isOpen) => isOpen && ((reason.value = ''), (tells.value = Boolean(props.email))))
</script>

<template>
  <DialogShell v-model:open="open" :title="__('Refuse this request?')" size="lg" :footer-divider="false" :close-disabled="loading">
    <p class="m-0 mb-4 text-p-base text-ink-gray-7">{{ __('No account opens. You can still accept it later.') }}</p>
    <Textarea v-model="reason" :label="__('Reason, for your team')" :rows="2" :maxlength="500" />
    <label class="neo-row mt-4">
      <span class="min-w-0 flex-1">
        <span class="neo-line__name block">{{ __('Tell them by e-mail') }}</span>
        <span class="neo-line__meta block break-words">
          {{ email ? __('To {0}. The reason is not in it.', [email]) : __('They left no e-mail address.') }}
        </span>
      </span>
      <Switch v-model="tells" size="sm" :disabled="!email" :aria-label="__('Tell them by e-mail')" />
    </label>
    <div v-if="tells" class="neo-card neo-card--sand mt-2 !px-[18px] !py-3.5">
      <p v-for="line in lines" :key="line" class="m-0 text-p-base">{{ line }}</p>
    </div>
    <template #footer="{ buttonSize }">
      <div class="grid grid-cols-2 gap-2 sm:flex sm:justify-end">
        <Button :size="buttonSize" :label="__('Cancel')" :disabled="loading" @click="open = false" />
        <Button :size="buttonSize" variant="solid" theme="red" :label="__('Refuse', null, 'A business account request')" :loading="loading" @click="emit('refuse', { reason: reason.trim(), notify: tells ? 1 : 0 })" />
      </div>
    </template>
  </DialogShell>
</template>
