<!-- //// Neoffice — added file (no upstream equivalent).
     The window of a question (readme §6.18, sizes S and M): centred on its veil, its eyebrow above the title in Forum, the
     cross, 32px of air, and a foot with the sentence at the left, the way out, then the one ink action (↵). -->
<script setup>
import { Button } from 'frappe-ui'
import { DialogContent, DialogOverlay, DialogPortal, DialogRoot, DialogTitle } from 'reka-ui'
import { useFocusReturn } from '../../utils/focusReturn'

const props = defineProps({
  eyebrow: { type: String, default: '' },
  title: { type: String, required: true },
  action: { type: String, required: true },
  loading: { type: Boolean, default: false },
  disabled: { type: Boolean, default: false },
  // A window that only tells something has one way out, its action.
  tells: { type: Boolean, default: false },
})
const emit = defineEmits(['submit'])
const open = defineModel('open', { type: Boolean, required: true })
const returnFocus = useFocusReturn(open)
</script>

<template>
  <DialogRoot v-model:open="open">
    <DialogPortal>
      <DialogOverlay class="neo-drawer__veil" />
      <DialogContent class="neo-question" :aria-describedby="undefined" @close-auto-focus="returnFocus">
        <button type="button" class="neo-drawer__close" :aria-label="__('Close')" @click="open = false">
          <span class="lucide-x size-5" aria-hidden="true" />
        </button>
        <p v-if="props.eyebrow" class="neo-eyebrow m-0 pe-10">{{ props.eyebrow }}</p>
        <DialogTitle class="neo-question__title">{{ props.title }}</DialogTitle>
        <form class="contents" @submit.prevent="!props.disabled && !props.loading && emit('submit')">
          <div class="neo-question__body"><slot /></div>
          <div class="neo-question__foot">
            <div class="me-auto min-w-0"><slot name="foot" /></div>
            <Button v-if="!props.tells" variant="outline" size="md" :label="__('Cancel')" @click="open = false">
              <template #suffix><kbd class="neo-key">Esc</kbd></template>
            </Button>
            <Button variant="solid" theme="gray" size="md" type="submit" :label="props.action" :loading="props.loading" :disabled="props.disabled">
              <template #suffix><kbd class="neo-key">↵</kbd></template>
            </Button>
          </div>
        </form>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
