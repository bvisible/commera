<!-- //// Neoffice — added file (no upstream equivalent). Settings → Returns → the sheet slipped into each parcel (design board
     12/m2): which label it bears, on which paper, and the shop's advice. It prints with the packing slip (PackagePrint.vue). -->
<script setup>
import { computed } from 'vue'
import { Button, Select, SettingsRow, Switch } from 'frappe-ui'
import { __ } from '../../data/translation'
import { changeTip, SHEET_PAPERS, sheetLabelNote, sheetLabels, sheetUrl } from './returnSettings'

const props = defineProps({
  page: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  said: { type: String, default: '' },
  store: { type: Function, required: true },
})

const sheet = computed(() => props.page.sheet)
const save = (patch) => props.store('sheet', { sheet: JSON.stringify(patch) })

async function saveTip(index, part, event) {
  const field = event.target
  // An emptied title brings back the advice it was given with: the field shows what is kept.
  if (await save({ tips: changeTip(sheet.value.tips, index, { [part]: field.value }) })) field.value = sheet.value.tips[index][part]
}
const look = (isTrial) => window.open(sheetUrl(isTrial), '_blank', 'noopener')
</script>

<template>
  <div>
    <SettingsRow :title="__('Slip a return sheet into each parcel')" :description="__('It prints with the packing slip: how to try, how to send back.')">
      <Switch
        size="sm"
        :aria-label="__('Slip a return sheet into each parcel')"
        :model-value="sheet.on"
        :disabled="busy"
        @update:model-value="save({ on: $event ? 1 : 0 })"
      />
    </SettingsRow>

    <div v-if="sheet.on" class="mb-3.5 border-s-[3px] border-outline-gray-2 ps-5" data-return-sheet>
      <SettingsRow :title="__('The label printed on it')" :description="sheetLabelNote(page)">
        <div class="w-full sm:w-60">
          <Select
            class="w-full"
            :aria-label="__('The label printed on it')"
            :model-value="sheet.label"
            :options="sheetLabels(sheet)"
            :disabled="busy"
            @update:model-value="save({ label: $event })"
          />
        </div>
      </SettingsRow>
      <SettingsRow :title="__('The paper', null, 'Return sheet')" :description="__('With a peel-off label: A4, a sticky quarter of the page at the bottom right.')">
        <div class="w-full sm:w-60">
          <Select
            class="w-full"
            :aria-label="__('The paper', null, 'Return sheet')"
            :model-value="sheet.paper"
            :options="SHEET_PAPERS"
            :disabled="busy"
            @update:model-value="save({ paper: $event })"
          />
        </div>
      </SettingsRow>

      <div class="py-3.5" role="group" aria-labelledby="return-tips">
        <p id="return-tips" class="text-base-medium text-ink-gray-8">{{ __('Your advice before they decide') }}</p>
        <div class="neo-tips mt-2.5">
          <div v-for="(tip, index) in sheet.tips" :key="index" class="neo-tip">
            <textarea
              :value="tip.title"
              class="neo-tip__title"
              rows="1"
              maxlength="40"
              :aria-label="__('Advice {0}', [index + 1], 'Return sheet')"
              :disabled="busy"
              @keydown.enter.prevent="$event.target.blur()"
              @change="saveTip(index, 'title', $event)"
            />
            <textarea
              :value="tip.text"
              class="neo-tip__text"
              rows="2"
              maxlength="120"
              :aria-label="__('Advice {0}: the details', [index + 1], 'Return sheet')"
              :disabled="busy"
              @change="saveTip(index, 'text', $event)"
            />
          </div>
        </div>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <Button :label="__('See the sheet')" variant="outline" theme="gray" icon-left="lucide-eye" @click="look(false)" />
          <Button :label="__('Print a trial')" variant="ghost" theme="gray" icon-left="lucide-printer" @click="look(true)" />
        </div>
      </div>
    </div>
    <p v-if="said" class="neo-error m-0 pb-3.5" role="alert">{{ said }}</p>
  </div>
</template>
