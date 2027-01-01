<!-- //// Neoffice — added file (no upstream equivalent): Home's button that brings the former shop over -->
<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Button, Dialog, Skeleton, toast } from 'frappe-ui'
import NeoFreeDeliveries from './NeoFreeDeliveries.vue'
import NeoLeftBehind from './NeoLeftBehind.vue'
import { canPublish } from '../../data/boot'
import { trySubmit, useAdminAction, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { isAnswered } from '../../data/collection'
import { callShops } from '../../data/shops'
import { count } from '../../data/format'
import { sayDuration, siteToAnswerFor } from '../../data/takeover'
import { __ } from '../../data/translation'

const props = defineProps({ takeover: { type: Object, required: true }, closure: { type: Object, default: () => ({}) } })
const emit = defineEmits(['change'])
const EVERY = 5000
const oldSettings = '/app/webshop-settings'

const isAsking = ref(false)
const startAction = useAdminAction('takeover.start_takeover')
// Asked with the window, not with Home: it checks every product of the former shop.
const leftBehind = useAdminRead('takeover.get_left_behind', { immediate: false, quiet: true })
// What only the merchant knows of a free delivery: sent, or collected in store. Not read, it is asked on Home afterwards.
const deliveries = useAdminRead('takeover.get_free_deliveries', { immediate: false, quiet: true })
const questions = computed(() => deliveries.data ?? [])
const choices = reactive({})
watch(questions, (asked) => {
  for (const { rule, answer } of asked) choices[rule] ??= answer
})
const isHeldBack = computed(
  () => ((leftBehind.loading || deliveries.loading) && !isLate.value) || !isAnswered(questions.value, choices),
)
const PATIENCE = 10_000
const isLate = ref(false)
let patience = null

function ask() {
  leftBehind.reload()
  deliveries.reload()
  isAsking.value = true
  isLate.value = false
  clearTimeout(patience)
  patience = setTimeout(() => (isLate.value = true), PATIENCE)
}

async function start(close) {
  if (!(await trySubmit(startAction, questions.value.length ? { deliveries: { ...choices } } : {}))) return
  close()
  emit('change')
}

// The takeover waits for one website: the new shop would open closed on it. The other answer is « Close the shop », beside.
const site = computed(() => siteToAnswerFor(props.takeover))
const isPuttingOnline = ref(false)

async function putOnline() {
  isPuttingOnline.value = true
  const { error } = await callShops('put_site_online', { shop: site.value.name })
  isPuttingOnline.value = false
  if (error) return toast.error(errorMessage(error))
  emit('change')
}

// The first of the products the shop would have opened without; the sentence above says how many they are.
const missing = computed(() => (props.takeover.status === 'failed' && !site.value && props.takeover.stopped?.products) || [])
const others = computed(() => (props.takeover.stopped?.count ?? 0) - missing.value.length)

// No socket is open in the dashboard: the end of the job is asked for.
let timer = null
watch(
  () => props.takeover.status === 'running',
  (isRunning) => {
    clearInterval(timer)
    if (isRunning) timer = setInterval(() => emit('change'), EVERY)
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  clearInterval(timer)
  clearTimeout(patience)
})
</script>

<template>
  <ul v-if="missing.length" class="m-0 mb-2 w-full list-none p-0">
    <li v-for="(product, index) in missing" :key="index" class="neo-row">
      <span class="min-w-0 flex-1">
        <span class="block break-words text-p-base text-ink-gray-8">{{ product.title }}</span>
        <span class="neo-line__meta block break-words">{{ product.reason }}</span>
      </span>
    </li>
    <li v-if="others > 0" class="neo-row text-p-base text-ink-gray-6">{{ __('and {0} more', [count(others)]) }}</li>
  </ul>
  <Button
    v-if="canPublish && site"
    variant="solid"
    size="md"
    :label="__('Put the website online')"
    :loading="isPuttingOnline"
    @click="putOnline"
  />
  <Button
    v-else-if="canPublish"
    variant="solid"
    size="md"
    icon-left="lucide-store"
    :label="takeover.status === 'failed' ? __('Try again') : __('Bring my shop over')"
    :loading="takeover.status === 'running'"
    @click="ask"
  />
  <!-- Until then the former shop serves the visitors by its own settings: its only door from here. -->
  <Button v-if="canPublish && takeover.status !== 'running'" variant="ghost" size="md" :label="__('Settings of the former shop')" icon-right="lucide-external-link" :href="oldSettings" target="_blank" />
  <Dialog
    v-model:open="isAsking"
    :title="__('Bring your shop over?')"
    icon="lucide-store"
    :actions="[{ label: __('Bring my shop over'), variant: 'solid', disabled: isHeldBack, onClick: ({ close }) => start(close) }]"
  >
    <p class="m-0 text-p-base text-ink-gray-7">
      {{ __('The products, categories, addresses and settings of the former shop come into the new one, which then opens to visitors.') }}
    </p>
    <p class="mb-0 mt-3 text-p-base text-ink-gray-7">
      {{ sayDuration(takeover.products) }}
      <template v-if="takeover.old_shop_serves && !closure.closed">{{ __('Your former shop keeps selling meanwhile.') }}</template>
    </p>
    <NeoFreeDeliveries v-if="questions.length" :questions="questions" :choices="choices" @choose="(rule, place) => (choices[rule] = place)" />
    <div v-if="leftBehind.loading" class="mt-5 flex flex-col gap-3" role="status" :aria-label="__('Looking for what will not come over')">
      <Skeleton v-for="row in 3" :key="row" class="h-9 w-full rounded-lg" />
    </div>
    <p v-else-if="leftBehind.error" class="neo-note mt-5">{{ __('What will not come over could not be read. The home page will say it afterwards.') }}</p>
    <NeoLeftBehind v-else :lines="leftBehind.data ?? []" />
  </Dialog>
</template>
