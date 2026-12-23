<!-- //// Neoffice — added file (no upstream equivalent).
     Where an action on several products stands, then its report: what was done, what stays aside and why. Closed on the way,
     the work goes on. -->
<script setup>
import { computed, ref, watch } from 'vue'
import NeoQuestion from './NeoQuestion.vue'
import { productRoute } from '../../ia/routes'
import { errorMessage } from '../../data/errors'
import { reportTitle } from '../product/bulkProducts'
import { __ } from '../../data/translation'

const props = defineProps({ report: { type: Object, required: true }, resume: { type: Function, required: true } })
const open = defineModel('open', { type: Boolean, required: true })

const isOver = computed(() => ['done', 'stopped'].includes(props.report.status))
const share = computed(() => (props.report.total ? Math.round((props.report.seen / props.report.total) * 100) : 0))
const isStopped = computed(() => props.report.status === 'stopped')
const refusal = ref('')
const isWorking = ref(false)
watch(open, () => (refusal.value = ''))

async function submit() {
  if (!isStopped.value) return (open.value = false)
  isWorking.value = true
  const error = await props.resume()
  isWorking.value = false
  refusal.value = error ? errorMessage(error) : ''
}
</script>

<template>
  <NeoQuestion v-model:open="open" :title="reportTitle(props.report)" :action="isStopped ? __('Continue') : __('Close')" :tells="!isStopped" :loading="isWorking" @submit="submit">
    <div v-if="!isOver" role="status">
      <p class="m-0 text-p-base text-ink-gray-7 tabular-nums">{{ __('{0} of {1} products', [props.report.seen, props.report.total]) }}</p>
      <div class="neo-progress mt-3"><div :style="{ width: `${share}%` }" /></div>
      <p class="neo-line__meta mb-0 mt-3">{{ __('You can close this window: the work goes on.') }}</p>
    </div>
    <template v-else>
      <p v-if="isStopped" class="m-0 text-p-base text-ink-gray-7">
        {{ __('{0} of the {1} products were gone through. Continue does the others: what is done stays done.', [props.report.seen, props.report.total]) }}
      </p>
      <p v-else-if="props.report.unchanged" class="neo-line__meta m-0">
        {{ props.report.unchanged === 1 ? __('1 was already so.') : __('{0} were already so.', [props.report.unchanged]) }}
      </p>
      <template v-for="part in ['aside', 'notes']" :key="part">
        <template v-if="props.report[part].length">
          <p class="neo-eyebrow mb-1 mt-5">{{ part === 'aside' ? __('Stay as they were') : __('To look at') }}</p>
          <div v-for="row in props.report[part]" :key="row.item" class="neo-price-row">
            <div class="min-w-0 flex-1">
              <RouterLink :to="productRoute(row.item)" class="neo-line__name neo-link break-words">{{ row.title }}</RouterLink>
              <p class="neo-line__meta m-0">{{ row.reason }}</p>
            </div>
          </div>
        </template>
      </template>
    </template>
    <template #foot>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
    </template>
  </NeoQuestion>
</template>
