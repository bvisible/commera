<!-- //// Neoffice — added file (no upstream equivalent).
     The window docked at the right (readme §6.18 « Fixed rules of placement »): full height, the free space only at the left,
     a card 12px from the edges that says what it is about and holds the cross. Under 768px it takes the whole screen. What it
     holds is saved as it is typed, so closing loses nothing: a caller with something to flush says so with `beforeClose`. -->
<script setup>
import { DialogContent, DialogOverlay, DialogPortal, DialogRoot, DialogTitle } from 'reka-ui'
import { useFocusReturn } from '../../utils/focusReturn'

const props = defineProps({
  eyebrow: { type: String, default: '' },
  title: { type: String, required: true },
  small: { type: Boolean, default: false },
  // Runs before the window closes; resolving false keeps it open.
  beforeClose: { type: Function, default: null },
})

const open = defineModel('open', { type: Boolean, required: true })
const returnFocus = useFocusReturn(open)

async function requestClose() {
  if (props.beforeClose && (await props.beforeClose()) === false) return
  open.value = false
}
</script>

<template>
  <DialogRoot :open="open" @update:open="(value) => (value ? (open = true) : requestClose())">
    <DialogPortal>
      <DialogOverlay class="neo-drawer__veil" />
      <DialogContent class="neo-drawer" :class="{ 'neo-drawer--small': props.small }" :aria-describedby="undefined" @close-auto-focus="returnFocus">
        <div class="neo-drawer__main">
          <p v-if="props.eyebrow" class="neo-eyebrow m-0">{{ props.eyebrow }}</p>
          <div class="flex flex-wrap items-center gap-3">
            <DialogTitle class="neo-drawer__title">{{ props.title }}</DialogTitle>
            <slot name="title-extra" />
          </div>
          <div class="neo-drawer__body">
            <slot />
          </div>
          <div v-if="$slots.foot" class="neo-drawer__foot">
            <slot name="foot" />
          </div>
        </div>
        <aside class="neo-drawer__rail">
          <button type="button" class="neo-drawer__close" :aria-label="__('Close')" @click="requestClose">
            <span class="lucide-x size-5" aria-hidden="true" />
          </button>
          <slot name="rail" />
        </aside>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
