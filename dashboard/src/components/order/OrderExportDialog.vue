<!-- //// Neoffice — added file (no upstream equivalent).
     « Export » of the orders (design board 34): the ones on screen or a period, a row per order or per item, Excel or CSV. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { DatePicker, TabButtons } from 'frappe-ui'
import NeoQuestion from '../neo/NeoQuestion.vue'
import { createAdminCaller } from '../../data/adminCaller'
import { fetchAdminFile } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { DAY_FORMAT } from '../../data/neoGiftCards'
import { __ } from '../../data/translation'
import { actionText, exportParams, fileNameOf, isPeriod, monthSoFar, onScreenText, ordersText } from './orderExport'

const props = defineProps({
  // The tab on screen: { label, count, isNarrowed }.
  view: { type: Object, required: true },
  // What the list on screen asks the server for, without its page.
  narrowed: { type: Object, required: true },
})
const open = defineModel('open', { type: Boolean, required: true })

const { attempt } = createAdminCaller('order_export.')
const form = reactive({ scope: 'screen', period: monthSoFar(), per: 'order', format: 'xlsx' })
const inPeriod = ref(null)
const refusal = ref('')
const isWorking = ref(false)

watch(open, (isOpen) => {
  if (!isOpen) return
  Object.assign(form, { scope: 'screen', period: monthSoFar(), per: 'order', format: 'xlsx' })
  refusal.value = ''
})

let asked = 0
watch(
  [open, () => form.period.from, () => form.period.to],
  async () => {
    const mine = (asked += 1)
    inPeriod.value = null
    refusal.value = ''
    if (!open.value || !isPeriod(form.period)) return
    const { data, error } = await attempt('get_export_count', { from_date: form.period.from, to_date: form.period.to }, { quiet: true })
    // The days changed while the server was counting: this answer is for the ones before.
    if (mine !== asked) return
    if (error) refusal.value = errorMessage(error)
    else inPeriod.value = data.count
  },
  { immediate: true },
)

const count = computed(() => (form.scope === 'screen' ? props.view.count : inPeriod.value))
const periodText = computed(() => {
  if (!isPeriod(form.period)) return __('Choose the first and the last day.')
  return inPeriod.value === null ? __('Counting the orders…') : ordersText(inPeriod.value)
})

async function submit() {
  isWorking.value = true
  refusal.value = ''
  try {
    const answer = await fetchAdminFile('order_export.download_orders', exportParams(form, props.narrowed))
    save(await answer.blob(), fileNameOf(answer.headers.get('Content-Disposition'), `orders.${form.format}`))
    open.value = false
  } catch (error) {
    refusal.value = errorMessage(error, __('The file could not be made. Try again.'))
  } finally {
    isWorking.value = false
  }
}

function save(blob, name) {
  const link = Object.assign(document.createElement('a'), { href: URL.createObjectURL(blob), download: name })
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
</script>

<template>
  <NeoQuestion
    v-model:open="open"
    :eyebrow="__('Orders')"
    :title="__('Export')"
    :action="actionText(count)"
    :loading="isWorking"
    :disabled="!count"
    @submit="submit"
  >
    <div class="grid gap-2.5" role="radiogroup" :aria-label="__('Orders to export')">
      <label class="neo-choice">
        <input v-model="form.scope" type="radio" name="export-scope" value="screen" />
        <span class="min-w-0">
          <span class="neo-line__name block">{{ __('The orders on screen') }}</span>
          <span class="neo-line__meta block">{{ onScreenText(props.view) }}</span>
        </span>
      </label>
      <label class="neo-choice">
        <input v-model="form.scope" type="radio" name="export-scope" value="period" />
        <span class="min-w-0">
          <span class="neo-line__name block">{{ __('A period') }}</span>
          <span class="neo-line__meta block" aria-live="polite">{{ periodText }}</span>
        </span>
      </label>
    </div>
    <div v-if="form.scope === 'period'" class="mt-4 grid gap-x-4 gap-y-3 sm:grid-cols-2">
      <DatePicker v-model="form.period.from" :format="DAY_FORMAT" :label="__('From', null, 'The first day of a period')" />
      <DatePicker v-model="form.period.to" :format="DAY_FORMAT" :label="__('To', null, 'The last day of a period')" />
    </div>
    <div class="mt-4 grid gap-x-4 gap-y-3 sm:grid-cols-2">
      <div>
        <p id="export-per" class="neo-label m-0 mb-1.5">{{ __('One row per') }}</p>
        <TabButtons
          v-model="form.per"
          aria-labelledby="export-per"
          :options="[
            { label: __('Order', null, 'A customer order'), value: 'order' },
            { label: __('Item', null, 'A line of an order'), value: 'item' },
          ]"
        />
      </div>
      <div>
        <p id="export-format" class="neo-label m-0 mb-1.5">{{ __('Format', null, 'Of a file') }}</p>
        <TabButtons
          v-model="form.format"
          aria-labelledby="export-format"
          :options="[
            { label: 'Excel', value: 'xlsx' },
            { label: 'CSV', value: 'csv' },
          ]"
        />
      </div>
    </div>
    <template #foot>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
    </template>
  </NeoQuestion>
</template>
