<script setup>
import { Button } from 'frappe-ui'
import SettingsPanelHeader from './SettingsPanelHeader.vue'
//// Neoffice — Escape goes back one level here, like Back (utils/escapeBack.js); unsaved input is asked about first.
import { ref } from 'vue'
import { __ } from '../../data/translation'
import { confirmLeave } from '../../utils/confirmLeave'
import { useEscapeBack } from '../../utils/escapeBack'
////

//// Neoffice — `props` is read by stepBack below.
const props = defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
  // While a request runs whose answer this screen must show.
  isBackDisabled: { type: Boolean, default: false },
  //// Neoffice — a screen that holds input not saved yet says so, and Back and Escape ask before dropping it.
  dirty: { type: Boolean, default: false },
})

const emit = defineEmits(['back'])

//// Neoffice — Escape goes back one level, like Back, instead of closing the whole settings dialog.
const header = ref(null)

async function stepBack() {
  if (props.isBackDisabled) return
  const question = [__('Discard changes?'), __('What you entered here is not saved.'), __('Discard')]
  if (props.dirty && !(await confirmLeave(...question))) return
  emit('back')
}

useEscapeBack(() => header.value?.$el, stepBack)
////
</script>

<template>
  <!-- //// Neoffice — the ref is the element Escape is checked against. -->
  <SettingsPanelHeader ref="header" :title="title" :description="description">
    <template #actions>
      <!-- //// Neoffice — `stepBack`: Back asks first while the screen holds input that is not saved. -->
      <Button
        class="touch-target"
        :label="__('Back')"
        icon-left="lucide-arrow-left rtl:-scale-x-100"
        :disabled="isBackDisabled"
        @click="stepBack"
      />
      <!-- Saving differs per screen: one emits, one submits a form. -->
      <slot name="actions" />
    </template>
  </SettingsPanelHeader>
</template>
