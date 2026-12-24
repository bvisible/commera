<!-- //// Neoffice — added file (no upstream equivalent).
     « Be found on Google » in the Storefront report: how many products are ready, what the others lack, and the window that
     says which (NeoGoogleReadyDrawer, Home's own). -->
<script setup>
import { computed, ref } from 'vue'
import { Button, Skeleton } from 'frappe-ui'
import NeoGoogleReadyDrawer from '../home/NeoGoogleReadyDrawer.vue'
import NeoMeter from './NeoMeter.vue'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count } from '../../data/format'
import { __ } from '../../data/translation'

const read = useAdminRead('google_readiness.get_google_readiness', { quiet: true })
const isOpen = ref(false)
const share = computed(() => (read.data?.total ? (100 * read.data.ready) / read.data.total : 0))
const lacks = computed(() => {
  const { photo, description, title } = read.data?.counts ?? {}
  return [
    [__('Without a photo'), photo],
    [__('Without a text'), description],
    [__('Same title'), title],
  ].filter(([, found]) => found)
})
const storeUrl = `${window.location.origin}/`
</script>

<template>
  <!-- Nothing on sale yet: nothing to be found -->
  <section v-if="read.data?.total !== 0" class="rounded-5 border border-outline-gray-1 p-4">
    <div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
      <div class="min-w-0">
        <h2 class="text-lg-semibold text-ink-gray-8">{{ __('Be found on Google') }}</h2>
        <p class="mt-1 text-sm text-ink-gray-5">{{ __('A photo, a text and a title of its own for each product on sale.') }}</p>
      </div>
      <Button v-if="read.data" variant="outline" :label="__('See the products')" @click="isOpen = true" />
    </div>

    <p v-if="read.error && !read.data" class="neo-error" role="alert">{{ errorMessage(read.error) }}</p>
    <Skeleton v-else-if="!read.data" class="mt-4 h-16 w-full rounded-4" />
    <template v-else>
      <p class="mt-4 text-2xl text-ink-gray-9 tabular-nums">{{ __('{0} out of {1}', [count(read.data.ready), count(read.data.total)]) }}</p>
      <p class="mt-1 text-sm text-ink-gray-6">{{ __('Products ready') }}</p>
      <NeoMeter class="mt-3" :share="share" />
      <p v-if="lacks.length" class="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm text-ink-gray-6">
        <span v-for="[label, found] in lacks" :key="label" class="tabular-nums">{{ label }} : {{ count(found) }}</span>
      </p>
    </template>

    <NeoGoogleReadyDrawer v-model:open="isOpen" :store-url="storeUrl" :summary="read.data ?? null" />
  </section>
</template>
