<!-- //// Neoffice — added file (no upstream equivalent).
     « + Create » makes the tab's own document; the joined ▾ opens what else can be made there (readme §6.13). One control: the
     corners are round on the outside only (§6.18, « A button and its arrow are one control »). -->
<script setup>
import { Button, Dropdown } from 'frappe-ui'

defineProps({
  // What the button makes, read by a screen reader and shown on hover.
  makes: { type: String, required: true },
  options: { type: Array, default: () => [] },
})
const emit = defineEmits(['create'])
</script>

<template>
  <div class="neo-split">
    <Button :label="__('Create')" icon-left="lucide-plus" variant="solid" theme="gray" size="md" :aria-label="makes" :title="makes" @click="emit('create')" />
    <Dropdown v-if="options.length" :options="options" align="end">
      <Button icon="lucide-chevron-down" variant="solid" theme="gray" size="md" :label="__('More actions')" />
    </Dropdown>
  </div>
</template>
