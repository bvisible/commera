<!-- //// Neoffice — added file (no upstream equivalent).
     The business accounts that were refused, the latest first: one opens again, and can still be accepted. -->
<script setup>
import { watch } from 'vue'
import { Button, Skeleton } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import { originOf, sayRefused } from './accountRequest'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { __ } from '../../data/translation'

const emit = defineEmits(['pick'])
const open = defineModel('open', { type: Boolean, required: true })
const read = useAdminRead('account_requests.get_refused_account_requests', { immediate: false, quiet: true })
watch(open, (isOpen) => isOpen && read.reload(), { immediate: true })

const metaOf = (row) => [row.answered && sayRefused(row.answered), originOf(row.origin), row.shop, row.reason].filter(Boolean).join(' · ')
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Business account requests')" :title="__('Refused requests')">
    <p v-if="read.error && !read.data" class="neo-note">
      <span class="min-w-0 flex-1">{{ errorMessage(read.error) }}</span>
      <Button :label="__('Try again')" variant="ghost" @click="read.reload()" />
    </p>
    <div v-else-if="!read.data" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 3" :key="row" class="h-12 w-full rounded-lg" />
    </div>
    <div v-for="row in read.data ?? []" v-else :key="row.key" class="neo-row">
      <span class="min-w-0 flex-1">
        <span class="neo-line__name block break-words" dir="auto">{{ row.title }}</span>
        <span class="neo-line__meta block break-words first-letter:uppercase">{{ metaOf(row) }}</span>
      </span>
      <button type="button" class="neo-textlink shrink-0" @click="emit('pick', row.key)">{{ __('See the request') }}</button>
    </div>
    <template #rail>
      <p class="neo-help m-0 pe-8">{{ __('A refused request opens no account. You can still accept it.') }}</p>
    </template>
  </NeoDrawer>
</template>
