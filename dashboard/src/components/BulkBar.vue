<script setup>
import { computed, ref } from 'vue' //// Neoffice
import { useElementBounding } from '@vueuse/core' //// Neoffice
import { Button } from 'frappe-ui'

defineProps({
  count: { type: Number, required: true },
  // Whole sentences from the caller, so each translates with its own noun and plural.
  selectedLabel: { type: String, required: true },
  emptyLabel: { type: String, required: true },
  // A bulk action is running: every action, and Done, waits for it rather than racing it.
  busy: { type: Boolean, default: false },
  //// Neoffice — the boxes stand there without a mode to leave: the way out is a cross that unticks, not « Done ».
  ticks: { type: Boolean, default: false },
})

const emit = defineEmits(['done'])

//// Neoffice — centred over the list, not over the window: the cockpit's menu takes the window's left side.
const place = ref(null)
const { left, width } = useElementBounding(place)
const centred = computed(() => (width.value ? { left: `${left.value}px`, right: `calc(100vw - ${left.value + width.value}px)` } : null))
</script>

<template>
  <!-- //// Neoffice — see `centred`. -->
  <div ref="place" aria-hidden="true" />
  <!-- //// Neoffice — the look of design board 05: the count on the signal's tint, 14px corners, the card's paper. -->
  <!-- Selection is a mode, not a permanent state: while it is on, a row click picks rather than opens,
       so the bar says so and offers a way out. Fixed at the bottom, so toggling it never moves the rows. -->
  <Transition
    appear
    enter-active-class="transition duration-200 ease-out motion-reduce:transition-none"
    enter-from-class="translate-y-3 opacity-0"
    leave-active-class="transition duration-150 ease-in motion-reduce:transition-none"
    leave-to-class="translate-y-3 opacity-0"
  >
    <!-- //// Neoffice — `neo-bulk` is the look, `centred` the place; upstream stretches the bar over the window. -->
    <div
      class="neo-bulk fixed inset-x-0 bottom-[calc(1.25rem+var(--toast-offset-bottom,0px))] z-30 mx-auto w-max max-w-[calc(100vw-1.5rem)]"
      :style="centred"
    >
      <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div class="flex min-w-0 items-center gap-2" aria-live="polite">
          <!-- //// Neoffice — the figure itself in the mark; upstream draws a tick there. -->
          <span v-if="count" class="neo-bulk__count" aria-hidden="true">{{ count }}</span>
          <div class="min-w-0">
            <p class="truncate text-base text-ink-gray-8">{{ count ? selectedLabel : emptyLabel }}</p>
            <p v-if="!count" class="text-sm text-ink-gray-5 max-sm:hidden">
              {{ __('Rows pick instead of opening while this is on.') }}
            </p>
          </div>
        </div>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <!-- A fieldset so every action a screen slots in is inert with nothing selected, whatever it
               is: each handler already returns early on an empty selection, which read as a dead click. -->
          <fieldset v-if="$slots.default" :disabled="!count || busy" class="flex flex-wrap gap-2 disabled:opacity-50">
            <slot :count="count" />
          </fieldset>
          <!-- //// Neoffice — outlined, or a cross beside boxes that stay: the bar's one ink button is its first action. -->
          <Button v-if="ticks" icon="lucide-x" variant="ghost" :label="__('Untick all')" :tooltip="__('Untick all')" :disabled="busy" @click="emit('done')" />
          <Button v-else :label="__('Done')" icon-left="lucide-check" variant="outline" theme="gray" :disabled="busy" @click="emit('done')" />
        </div>
      </div>
    </div>
  </Transition>
</template>
