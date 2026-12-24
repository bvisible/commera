<!-- //// Neoffice — added file (no upstream equivalent): Home's button that brings the former shop over -->
<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { Button, Dialog } from 'frappe-ui'
import { canPublish } from '../../data/boot'
import { trySubmit, useAdminAction } from '../../data/api'
import { __ } from '../../data/translation'

const props = defineProps({ takeover: { type: Object, required: true } })
const emit = defineEmits(['change'])
const EVERY = 5000

const isAsking = ref(false)
const startAction = useAdminAction('takeover.start_takeover')

async function start(close) {
  if (!(await trySubmit(startAction, {}))) return
  close()
  emit('change')
}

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
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <Button
    v-if="canPublish"
    variant="solid"
    size="md"
    icon-left="lucide-store"
    :label="takeover.status === 'failed' ? __('Try again') : __('Bring my shop over')"
    :loading="takeover.status === 'running'"
    @click="isAsking = true"
  />
  <Dialog
    v-model:open="isAsking"
    :title="__('Bring your shop over?')"
    icon="lucide-store"
    :message="__('The products, categories, addresses and settings of the former shop come into the new one, which then opens to visitors.')"
    :actions="[{ label: __('Bring my shop over'), variant: 'solid', onClick: ({ close }) => start(close) }]"
  />
</template>
