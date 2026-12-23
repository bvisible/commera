<!-- //// Neoffice — added file (no upstream equivalent).
     A buyer asks to send items back (design board m10): what, why, their photos, and the store's answer. -->
<script setup>
import { Button } from 'frappe-ui'
import FulfilmentItemRow from './FulfilmentItemRow.vue'
import { shortDateTime } from '../../data/format'
import { __ } from '../../data/translation'
import { deliveryLine, headlineOf } from './returnRequest'

const props = defineProps({
  request: { type: Object, required: true },
  itemsByDetail: { type: Object, required: true },
  currency: { type: String, default: undefined },
  busy: { type: Boolean, default: false },
})
defineEmits(['accept', 'refuse', 'receive'])

const itemOf = (line) => props.itemsByDetail[line.so_detail] ?? line
</script>

<template>
  <section
    class="overflow-hidden rounded-5 border border-[color:var(--neo-accent-rim)] bg-surface-base"
    :aria-label="headlineOf(request)"
    data-return-request
  >
    <header class="flex min-h-11 items-center gap-2.5 px-4 py-2">
      <span class="lucide-rotate-ccw size-4 shrink-0 text-ink-gray-7" aria-hidden="true" />
      <h2 class="min-w-0 flex-1 text-pretty text-base font-semibold text-ink-gray-9">{{ headlineOf(request) }}</h2>
      <span class="shrink-0 text-sm tabular-nums text-ink-gray-6">{{ shortDateTime(request.asked_on) }}</span>
    </header>
    <ul class="divide-y divide-outline-gray-1 border-t border-outline-gray-1">
      <FulfilmentItemRow
        v-for="line in request.lines"
        :key="line.so_detail"
        :item="itemOf(line)"
        :qty="line.qty"
        :currency="currency"
        :note="line.reason ? __('Reason: {0}', [line.reason]) : ''"
      />
    </ul>
    <div v-if="request.word || request.photos.length" class="space-y-3 border-t border-outline-gray-1 px-4 py-3">
      <p v-if="request.word" class="whitespace-pre-line break-words text-p-base text-ink-gray-8" dir="auto">{{ __('“{0}”', [request.word]) }}</p>
      <div v-if="request.photos.length" class="flex flex-wrap gap-2">
        <a
          v-for="(photo, index) in request.photos"
          :key="photo"
          :href="photo"
          target="_blank"
          rel="noopener"
          class="rounded-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-outline-gray-3"
        >
          <img :src="photo" :alt="__('Photo {0} of the buyer', [index + 1])" class="size-16 rounded-4 border border-outline-gray-2 object-cover" />
        </a>
      </div>
    </div>
    <footer class="flex flex-wrap items-center justify-end gap-x-3 gap-y-2 border-t border-outline-gray-1 px-4 py-3">
      <p class="me-auto text-sm text-ink-gray-6">{{ deliveryLine(request) }}</p>
      <div v-if="request.may_answer" class="flex gap-2">
        <Button :label="__('Refuse')" variant="subtle" theme="gray" :disabled="busy" @click="$emit('refuse')" />
        <Button
          v-if="request.status === 'requested'"
          :label="__('Accept the return')"
          variant="solid"
          theme="gray"
          :loading="busy"
          @click="$emit('accept')"
        />
        <Button
          v-else-if="request.in_desk"
          :label="__('Receive the return')"
          variant="solid"
          theme="gray"
          @click="$emit('receive')"
        />
      </div>
    </footer>
  </section>
</template>
