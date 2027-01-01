<!-- //// Neoffice — added file (no upstream equivalent).
     The cards of another system, in four steps: the file, its columns, what is in it, the result. It wears upstream's import
     of products (ImportDialog.vue), whose steps belong to products alone. -->
<script setup>
import { computed, ref } from 'vue'
import { Button } from 'frappe-ui'
import { DialogDescription } from 'reka-ui'
import DialogShell from '../DialogShell.vue'
import ImportResult from '../import/ImportResult.vue'
import CardColumnsStep from './import/CardColumnsStep.vue'
import CardFileStep from './import/CardFileStep.vue'
import CardReviewStep from './import/CardReviewStep.vue'
import { count } from '../../data/format'
import { createCardImport, LOST } from '../../data/giftCardImport'
import { downloadCorrections } from '../../data/neoGiftCards'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const open = defineModel('open', { type: Boolean, required: true })

const importer = createCardImport()
const { flow, wrong, missing, toAnswer, isBegun } = importer
const STEPS = [__('File', null, 'Step of an import'), __('Columns', null, 'Step of an import'), __('Check', null, 'Step of an import'), __('Done', null, 'Step of an import')]
const step = ref(0)
const shell = ref(null)

const ready = computed(() => flow.found?.ready ?? 0)
const blocked = computed(() => {
  if (step.value === 0) return flow.found ? '' : ' '
  if (step.value === 1) return missing.value.length ? __('Still needed: {0}', [missing.value.map((field) => field.label).join(', ')]) : flow.error
  if (!ready.value) return __('No line is ready.')
  return toAnswer.value
})
const nextLabel = computed(() => {
  if (step.value !== 2) return __('Continue')
  if (isBegun.value) return __('Go on')
  return ready.value === 1 ? __('Import 1 card') : __('Import {0} cards', [count(ready.value)])
})

function goTo(index) {
  step.value = index
  shell.value?.scrollToTop()
}
async function next() {
  if (blocked.value.trim() || flow.isReading) return
  if (step.value < 2) return goTo(step.value + 1)
  await importer.run()
  if (flow.isDone) goTo(3)
}

const leaving = () => {
  if (flow.isUnanswered) return LOST
  return flow.made ? __('{0} cards are made and stay. The others are not.', [count(flow.made)]) : __('No card is made yet.')
}
async function close() {
  if (flow.isRunning) return
  const isLost = Boolean(flow.file) && !flow.isDone
  if (isLost && !(await askConfirm({ title: __('Leave this import?'), message: leaving(), confirmLabel: __('Leave', null, 'Leave the page'), cancelLabel: __('Cancel') }))) return
  if (isLost) importer.forget()
  open.value = false
}

const leftOut = computed(() => [...wrong.value, ...flow.left])
</script>

<template>
  <DialogShell ref="shell" :open="open" :title="__('Import gift cards')" size="5xl" position="top" :dismissible="!flow.isRunning" close-button="always" :close-disabled="flow.isRunning" @update:open="(value) => value || close()">
    <template #header>
      <DialogDescription class="mt-1 text-p-sm tabular-nums text-ink-gray-6">{{ __('Step {0} of {1}', [step + 1, STEPS.length]) }} · {{ STEPS[step] }}</DialogDescription>
      <ol class="mt-4 flex gap-1" aria-hidden="true">
        <li v-for="(label, index) in STEPS" :key="label" class="h-1 flex-1 rounded-full transition-colors" :class="index > step ? 'bg-surface-gray-3' : 'bg-surface-gray-7'" />
      </ol>
    </template>

    <div class="sm:pt-2">
      <CardFileStep v-if="step === 0" :importer="importer" />
      <CardColumnsStep v-else-if="step === 1" :importer="importer" />
      <CardReviewStep v-else-if="step === 2" :importer="importer" />
      <ImportResult v-else :published="flow.made" :title="flow.made === 1 ? __('1 card imported') : __('{0} cards imported', [count(flow.made)])" :body="leftOut.length ? __('{0} lines were left out. Correct them in the file, then import it.', [count(leftOut.length)]) : __('They can be used in the shop and at the till. No email was sent.')">
        <Button v-if="leftOut.length" variant="subtle" icon-left="lucide-download" :label="__('Download the lines to correct')" @click="downloadCorrections(leftOut)" />
        <Button variant="solid" theme="gray" :label="__('See the cards')" @click="open = false" />
      </ImportResult>
    </div>

    <template v-if="step < 3" #footer="{ buttonSize }">
      <div class="flex flex-col gap-3 sm:flex-row sm:items-center">
        <p class="min-w-0 flex-1 text-p-sm text-ink-gray-7" aria-live="polite">
          <span v-if="step === 2 && flow.error" class="text-ink-red-7">{{ flow.error }}</span>
          <template v-else-if="flow.isRunning">{{ __('{0} of {1} cards made', [count(flow.made), count(ready)]) }}</template>
          <template v-else>{{ (step && blocked.trim()) || __('Nothing is saved before the last step.') }}</template>
        </p>
        <div class="flex gap-2 sm:ms-auto sm:items-center">
          <Button v-if="step" class="max-sm:flex-1" :size="buttonSize" icon-left="lucide-arrow-left rtl:-scale-x-100" :label="__('Back')" :disabled="flow.isRunning || isBegun" @click="goTo(step - 1)" />
          <Button
            class="tabular-nums max-sm:min-w-0 max-sm:flex-1"
            :size="buttonSize"
            variant="solid"
            theme="gray"
            :disabled="Boolean(blocked) || flow.isReading"
            :loading="flow.isRunning"
            :label="nextLabel"
            :icon-right="step === 2 ? undefined : 'lucide-arrow-right rtl:-scale-x-100'"
            @click="next"
          />
        </div>
      </div>
    </template>
  </DialogShell>
</template>
