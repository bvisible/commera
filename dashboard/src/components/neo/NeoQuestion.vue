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
  // As in NeoDrawer: runs before the window closes without its action; resolving false keeps it open.
  beforeClose: { type: Function, default: null },
})
const emit = defineEmits(['submit'])
const open = defineModel('open', { type: Boolean, required: true })
const returnFocus = useFocusReturn(open)

// The keyboard starts on the first field, else on the action: Enter does what the action shows, never the cross. An action
// that is not ready yet leaves it on the window, which hears Enter too.
const FIELDS = 'input:not([type="hidden"], :disabled), button[aria-haspopup]:not(:disabled)'
function startOnTheAnswer(event) {
  event.preventDefault()
  const start = event.target.querySelector('.neo-question__body')?.querySelector(FIELDS) ?? event.target.querySelector('[type="submit"]:not(:disabled)')
  ;(start ?? event.target).focus({ preventScroll: true })
}
async function requestClose() {
  if (props.beforeClose && (await props.beforeClose()) === false) return
  open.value = false
}
const answer = () => !props.disabled && !props.loading && emit('submit')
</script>

<template>
  <DialogRoot :open="open" @update:open="(value) => (value ? (open = true) : requestClose())">
    <DialogPortal>
      <DialogOverlay class="neo-drawer__veil" />
      <DialogContent class="neo-question" :aria-describedby="undefined" tabindex="-1" @keydown.enter.self="$event.repeat || answer()" @open-auto-focus="startOnTheAnswer" @close-auto-focus="returnFocus">
        <button type="button" class="neo-drawer__close" :aria-label="__('Close')" @click="requestClose">
          <span class="lucide-x size-5" aria-hidden="true" />
        </button>
        <p v-if="props.eyebrow" class="neo-eyebrow m-0 pe-10">{{ props.eyebrow }}</p>
        <DialogTitle class="neo-question__title">{{ props.title }}</DialogTitle>
        <!-- A key held down answers once: the next step is read before it is confirmed. -->
        <form class="contents" @keydown.enter="$event.repeat && $event.preventDefault()" @submit.prevent="answer">
          <div class="neo-question__body"><slot /></div>
          <div class="neo-question__foot">
            <div class="me-auto min-w-0"><slot name="foot" /></div>
            <Button v-if="!props.tells" variant="outline" size="md" :label="__('Cancel')" @click="requestClose">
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
