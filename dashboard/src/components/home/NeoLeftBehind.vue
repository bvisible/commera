<!-- //// Neoffice — added file (no upstream equivalent).
     What a takeover leaves for the merchant to do, then what it does not bring over: in its window before it, on Home after it. -->
<script setup>
import { computed } from 'vue'
import { groupLeftBehind } from '../../data/leftBehind'
import { __ } from '../../data/translation'

const props = defineProps({
  lines: { type: Array, required: true },
  // On Home a line leads where it is settled; before the takeover there is nothing to settle yet.
  leads: { type: Boolean, default: false },
})
const emit = defineEmits(['settle'])
const groups = computed(() => groupLeftBehind(props.lines))
</script>

<template>
  <section v-for="group in groups" :key="group.title">
    <h3 class="neo-eyebrow neo-section">{{ group.title }}</h3>
    <ul class="m-0 list-none p-0">
      <li v-for="line in group.lines" :key="line.key" class="neo-row">
        <span class="min-w-0 flex-1">
          <span class="block break-words text-p-base text-ink-gray-8">{{ line.text }}</span>
          <span v-if="line.to_do && !line.can_settle" class="neo-line__meta block">{{ __('Your administrator does this.') }}</span>
        </span>
        <button
          v-if="props.leads && line.can_settle"
          type="button"
          class="neo-textlink shrink-0"
          :aria-label="`${__('Open the settings')}: ${line.text}`"
          @click="emit('settle', line)"
        >
          {{ __('Open the settings') }}
        </button>
      </li>
    </ul>
  </section>
</template>
