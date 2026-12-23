<!-- //// Neoffice — added file (no upstream equivalent).
     The labels of the ticked products, one design of the ERP's label designer, as a PDF. -->
<script setup>
import { computed, onScopeDispose, ref, watch } from 'vue'
import { Select, TextInput, toast } from 'frappe-ui'
import NeoQuestion from './NeoQuestion.vue'
import { callBulk } from '../../data/bulkProducts'
import { errorMessage } from '../../data/errors'
import { tickedText } from '../product/bulkProducts'
import { __ } from '../../data/translation'

const props = defineProps({ items: { type: Array, required: true } })
const open = defineModel('open', { type: Boolean, required: true })

function showPdf(content) {
  if (pdf.value) URL.revokeObjectURL(pdf.value)
  const bytes = content && Uint8Array.from(atob(content), (letter) => letter.charCodeAt(0))
  pdf.value = bytes ? URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' })) : ''
}
onScopeDispose(() => showPdf(''))

const choices = ref(null)
const design = ref('')
const quantity = ref(1)
const pdf = ref('') // an address of this window only: the file is never on the site
const refusal = ref('')
const isWorking = ref(false)

watch(
  open,
  async (isOpen) => {
    if (!isOpen) return
    choices.value = null
    quantity.value = 1
    showPdf('')
    refusal.value = ''
    const { data, error } = await callBulk('get_labels', { item_codes: props.items })
    if (error) {
      refusal.value = errorMessage(error)
      return
    }
    choices.value = data
    design.value = data.designs[0] ?? ''
  },
  { immediate: true },
)
watch([design, quantity], () => showPdf(''))

const total = computed(() => (choices.value?.variants ?? 0) * (Number.parseInt(quantity.value, 10) || 0))
const action = computed(() => (total.value === 1 ? __('Make 1 label') : __('Make {0} labels', [total.value])))

async function submit() {
  isWorking.value = true
  refusal.value = ''
  const { data, error } = await callBulk('print_labels', { item_codes: props.items, design: design.value, quantity: quantity.value })
  isWorking.value = false
  if (error) refusal.value = errorMessage(error)
  else if (!data.pdf) refusal.value = __('No label could be made.')
  else {
    // A browser may hold back a window opened after a wait: the link stays in the foot.
    showPdf(data.pdf)
    if (data.left_out) toast.warning(data.left_out === 1 ? __('1 label could not be made') : __('{0} labels could not be made', [data.left_out]))
    window.open(pdf.value, '_blank', 'noopener')
  }
}
</script>

<template>
  <NeoQuestion
    v-model:open="open"
    :eyebrow="tickedText(props.items.length)"
    :title="__('Print the labels')"
    :action="action"
    :loading="isWorking"
    :disabled="!design || !total"
    @submit="submit"
  >
    <template v-if="choices">
      <p v-if="!choices.designs.length" class="m-0 text-p-base text-ink-gray-7">
        {{ __('No label design yet.') }}
        <a href="/app/label-designer" class="neo-link">{{ __('Create a label design') }}</a>
      </p>
      <div v-else class="flex flex-wrap gap-4">
        <Select v-model="design" class="min-w-56 flex-1" :label="__('Label')" :options="choices.designs" />
        <TextInput v-model="quantity" class="w-40" type="number" min="1" max="100" step="1" :label="__('Labels per variant')" />
      </div>
    </template>
    <div v-else-if="!refusal" class="grid h-16 place-content-center text-ink-gray-5" role="status">
      <span class="lucide-loader-circle size-5 animate-spin" aria-hidden="true" />
      <span class="sr-only">{{ __('Loading') }}</span>
    </div>
    <template #foot>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
      <a v-else-if="pdf" :href="pdf" target="_blank" rel="noopener" class="neo-link text-sm-semibold">{{ __('Open the labels') }}</a>
    </template>
  </NeoQuestion>
</template>
