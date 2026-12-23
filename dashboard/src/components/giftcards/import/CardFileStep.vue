<!-- //// Neoffice — added file (no upstream equivalent). The import of gift cards, step 1: the file. -->
<script setup>
import { Button, Spinner, useFileUpload } from 'frappe-ui'
import { count } from '../../../data/format'
import { fileSize } from '../../../data/importMapping'
import { __ } from '../../../data/translation'
import { useIsMobile } from '../../../utils/useIsMobile'

const props = defineProps({ importer: { type: Object, required: true } })
const { flow, choose, forget } = props.importer
const isMobile = useIsMobile()
const { upload } = useFileUpload()
const SENT = { private: true, fieldname: 'gift_card_import' } // the name lets the server find the file of an import left by a reload

function pick(event) {
  const file = event.target.files?.[0] ?? event.dataTransfer?.files?.[0]
  if (event.type === 'change') event.target.value = ''
  if (!file) return
  // Private: the file holds codes that can be spent. An empty one is not even sent: the site refuses it with no word.
  choose({ name: file.name, size: fileSize(file.size), isEmpty: !file.size }, async () => (await upload(file, SENT)).file_url)
}
</script>

<template>
  <div class="space-y-6">
    <div>
      <h2 class="text-lg-semibold text-ink-gray-9">{{ __('Send the list of your cards') }}</h2>
      <p class="mt-1.5 text-p-base text-ink-gray-6">{{ __('A CSV or Excel file with one line for each card: its code and what is left on it. A date and the email of the customer are read too, whatever the titles of the columns.') }}</p>
    </div>

    <div v-if="!flow.file" class="flex flex-col items-center justify-center rounded-5 border-2 border-dashed border-outline-gray-2 bg-surface-gray-1 px-6 py-12 text-center" @dragover.prevent @drop.prevent="pick">
      <div class="flex size-11 items-center justify-center rounded-full bg-surface-base text-ink-gray-6 shadow-sm">
        <span class="lucide-upload size-5" aria-hidden="true" />
      </div>
      <p class="mt-3 text-base text-ink-gray-7">{{ isMobile ? __('Choose your spreadsheet') : __('Drop your spreadsheet here') }}</p>
      <p class="mt-1 text-sm text-ink-gray-6">{{ __('.csv or .xlsx') }}</p>
      <input ref="fileInput" type="file" accept=".csv,.xlsx" class="hidden" @change="pick" />
      <Button class="mt-3" variant="solid" theme="gray" :label="__('Browse files')" @click="$refs.fileInput.click()" />
    </div>

    <div v-else class="rounded-5 border border-outline-gray-1 p-4">
      <div class="flex items-center gap-3">
        <div class="flex size-9 shrink-0 items-center justify-center rounded-4 bg-surface-gray-2 text-ink-gray-7">
          <span class="lucide-file-spreadsheet size-4" aria-hidden="true" />
        </div>
        <div class="min-w-0 flex-1">
          <div class="truncate text-base-semibold text-ink-gray-8">{{ flow.file.name }}</div>
          <div class="mt-0.5 text-sm tabular-nums text-ink-gray-6">
            {{ flow.file.size }}<template v-if="flow.found"> · {{ flow.found.total === 1 ? __('1 line') : __('{0} lines', [count(flow.found.total)]) }}</template>
          </div>
        </div>
        <Spinner v-if="flow.isReading" class="size-4" />
        <Button v-else variant="ghost" icon="lucide-x" :label="__('Remove file')" @click="forget" />
      </div>
      <p v-if="flow.isReading" class="mt-3 text-sm text-ink-gray-6">{{ __('Reading your file…') }}</p>
      <p v-else-if="flow.error" class="mt-3 text-p-sm text-ink-red-7" role="alert">{{ flow.error }}</p>
    </div>
  </div>
</template>
