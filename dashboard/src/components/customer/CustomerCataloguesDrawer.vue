<!-- //// Neoffice — added file (no upstream equivalent).
     What a reseller made: each catalogue with its link, each feed. The merchant closes a link or stops a feed, nothing else. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Skeleton, toast } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count } from '../../data/format'
import { __ } from '../../data/translation'
import { useCustomerCatalogues } from '../../data/useCustomerCatalogues'
import { askConfirm } from '../../utils/confirmDialog'

const props = defineProps({
  customerId: { type: String, required: true },
  customerName: { type: String, required: true },
})
const emit = defineEmits(['changed'])
const open = defineModel('open', { type: Boolean, required: true })

const request = useAdminRead('reseller_catalogues.list_customer_catalogues', {
  params: () => ({ customer: props.customerId }),
  quiet: true,
})
const detail = ref(null)
watch(() => request.data, (data) => data && (detail.value = data))

const closeLink = useAdminAction('reseller_catalogues.close_customer_catalogue_link')
const stopFeed = useAdminAction('reseller_catalogues.stop_customer_catalogue_feed')
const busy = ref('')

async function run(action, row, done, question) {
  if (!(await askConfirm({ ...question, cancelLabel: __('Cancel') }))) return
  busy.value = row.name
  try {
    const answer = await action.submit({ customer: props.customerId, name: row.name })
    if (!answer) return
    detail.value = answer
    emit('changed', answer)
    toast.success(done)
  } catch {
    // useAdminAction has already said why.
  } finally {
    busy.value = ''
  }
}

const close = (row) =>
  run(closeLink, row, __('Link closed'), {
    title: __('Close the link of « {0} »?', [row.title]),
    message: __('Whoever opens it reads that the catalogue is no longer shared. Their owner can open another one.'),
    confirmLabel: __('Close the link'),
  })
const stop = (row) =>
  run(stopFeed, row, __('Feed stopped'), {
    title: __('Stop the feed « {0} »?', [row.title]),
    message: __('Its address no longer answers. Their owner can give it a new one.'),
    confirmLabel: __('Stop', null, 'A product feed'),
  })

const access = useCustomerCatalogues({
  customer: props.customerId,
  name: props.customerName,
  access: () => detail.value,
  changed: (answer) => emit('changed', answer),
})
async function cut() {
  if (await access.cut()) open.value = false
}

const counts = computed(() => [
  [__('Catalogues'), detail.value.catalogues],
  [__('Open links'), detail.value.links],
  [__('Feeds'), detail.value.feeds],
])
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Customer')" :title="__('Catalogues of {0}', [customerName])">
    <p v-if="request.error && !detail" class="neo-note">
      {{ errorMessage(request.error) }}
      <Button :label="__('Try again')" variant="ghost" @click="request.reload()" />
    </p>
    <div v-else-if="!detail" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 4" :key="row" class="h-14 w-full rounded-lg" />
    </div>

    <template v-else>
      <p class="neo-eyebrow neo-section !mt-0"><span class="neo-num">1</span>{{ __('Catalogues') }}</p>
      <div v-for="row in detail.list" :key="row.name" class="neo-row">
        <span class="min-w-0 flex-1">
          <span class="neo-line__name block" dir="auto">{{ row.title }}</span>
          <span class="neo-line__meta block">{{ row.about }}</span>
          <span v-if="row.link" class="neo-line__meta block">{{ row.link }}</span>
        </span>
        <Button v-if="row.shared" variant="outline" :label="__('Close the link')" :loading="busy === row.name" @click="close(row)" />
        <span v-else class="neo-line__meta">
          {{ row.working ? __('In progress') : row.stopped ? __('Stopped', null, 'A catalogue') : __('No link') }}
        </span>
      </div>
      <p v-if="!detail.list.length" class="neo-help">{{ __('No catalogue at the moment.') }}</p>

      <p class="neo-eyebrow neo-section"><span class="neo-num">2</span>{{ __('Product feeds') }}</p>
      <div v-for="row in detail.feed_list" :key="row.name" class="neo-row">
        <span class="min-w-0 flex-1">
          <span class="neo-line__name block" dir="auto">{{ row.title }}</span>
          <span class="neo-line__meta block">{{ row.about }} · {{ row.read }}</span>
        </span>
        <Button
          v-if="row.open"
          variant="outline"
          :label="__('Stop', null, 'A product feed')"
          :loading="busy === row.name"
          @click="stop(row)"
        />
        <span v-else class="neo-line__meta">{{ __('Stopped', null, 'A product feed') }}</span>
      </div>
      <p v-if="!detail.feed_list.length" class="neo-help">{{ __('No feed at the moment.') }}</p>
    </template>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('This customer') }}</p>
      <p class="neo-rail__title">{{ customerName }}</p>
      <template v-if="detail">
        <p v-if="detail.group" class="neo-line__meta m-0 mb-2">{{ __('Group {0}', [detail.group]) }}</p>
        <dl class="m-0">
          <div v-for="[label, value] in counts" :key="label" class="neo-row items-start justify-between">
            <dt class="text-ink-gray-6">{{ label }}</dt>
            <dd class="m-0 min-w-0 text-end text-base-medium text-ink-gray-9">{{ count(value) }}</dd>
          </div>
        </dl>
        <p class="neo-help mt-3">{{ __('You see neither their selling prices nor their margins.') }}</p>
      </template>
      <div v-if="detail?.state === 'open'" class="mt-auto flex flex-col gap-3 pt-4">
        <Button variant="outline" size="md" :label="__('Cut the access')" :loading="access.busy.value === 'cut'" @click="cut" />
      </div>
    </template>
  </NeoDrawer>
</template>
