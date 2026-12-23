<!-- //// Neoffice — added file (no upstream equivalent).
     « Be found on Google » (design board 35): the products on sale that lack a photo, a text or a title of their own,
     each with the way to fill it, and beside them what the shop already does by itself. No score. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Skeleton } from 'frappe-ui'
import EmptyState from '../EmptyState.vue'
import Thumb from '../Thumb.vue'
import NeoDrawer from '../neo/NeoDrawer.vue'
import NeoMeter from '../neo/NeoMeter.vue'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count } from '../../data/format'
import { __ } from '../../data/translation'
import { productRoute } from '../../ia/routes'

const props = defineProps({
  storeUrl: { type: String, required: true },
  // Home's own read, whose list is that of « All ».
  summary: { type: Object, default: null },
})
const open = defineModel('open', { type: Boolean, required: true })
const router = useRouter()

const point = ref('')
const chosen = useAdminRead('google_readiness.get_google_readiness', { params: () => ({ point: point.value }), immediate: false, quiet: true })
watch(point, (value) => value && chosen.reload())
watch(open, (isOpen) => isOpen && (point.value = ''))

const list = computed(() => (point.value ? (chosen.loading ? null : chosen.data) : props.summary))
const left = computed(() => (props.summary ? props.summary.total - props.summary.ready : 0))
const share = computed(() => (props.summary?.total ? (100 * props.summary.ready) / props.summary.total : 0))

const filters = computed(() => {
  const counts = props.summary?.counts ?? {}
  return [
    { value: '', label: __('All'), count: left.value },
    { value: 'photo', label: __('Without a photo'), count: counts.photo },
    { value: 'description', label: __('Without a text'), count: counts.description },
    { value: 'title', label: __('Same title'), count: counts.title },
  ].filter((filter) => !filter.value || filter.count)
})

function lackText({ points, same_as: sameAs }) {
  const [photo, text] = ['photo', 'description'].map((one) => points.includes(one))
  const lacks = photo && text ? __('A photo and a text are missing') : photo ? __('A photo is missing') : text ? __('A text is missing') : ''
  const title = points.includes('title') && (sameAs ? __('Same title as “{0}”', [sameAs]) : __('Same title as another product'))
  return [lacks, title].filter(Boolean).join(' · ')
}

const DONE = {
  offers: () => __('Price, stock and reviews sent with each product'),
  sitemap: () => __('Sitemap kept up to date'),
  store: () => __('Address and opening hours of the shop'),
  addresses: () => __('A clear address for each product'),
}

function complete(row) {
  open.value = false
  router.push(productRoute(row.product, row.page))
}
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Your shop')" :title="__('Be found on Google')">
    <div class="neo-chips" role="group" :aria-label="__('What is missing')">
      <button v-for="filter in filters" :key="filter.value" type="button" class="neo-chip" :aria-pressed="point === filter.value" @click="point = filter.value">
        {{ filter.label }} <span class="tabular-nums text-ink-gray-5">{{ count(filter.count) }}</span>
      </button>
    </div>

    <p v-if="point && chosen.error" class="neo-error" role="alert">{{ errorMessage(chosen.error) }}</p>
    <Skeleton v-else-if="!list" class="mt-4 h-60 w-full rounded-xl" />
    <EmptyState v-else-if="!list.products.length" class="mt-4" icon="lucide-check" :title="__('Every product on sale is ready')" />
    <div v-else class="mt-3">
      <div v-for="row in list.products" :key="row.product" class="neo-set__row">
        <Thumb :image="row.image" size="size-11" />
        <span class="neo-set__text">
          <span class="neo-line__name">{{ row.title }}</span>
          <span class="neo-line__meta">{{ lackText(row) }}</span>
        </span>
        <Button variant="outline" size="md" :label="__('Complete', null, 'Fill what a product lacks')" :aria-label="__('Complete {0}', [row.title])" @click="complete(row)" />
      </div>
      <p v-if="list.listed > list.products.length" class="neo-help">{{ __('The first {0} of {1}.', [count(list.products.length), count(list.listed)]) }}</p>
    </div>

    <template #rail>
      <template v-if="props.summary">
        <p class="neo-eyebrow m-0 pe-8">{{ __('Products ready') }}</p>
        <p class="neo-rail__title mt-2">{{ __('{0} out of {1}', [count(props.summary.ready), count(props.summary.total)]) }}</p>
        <NeoMeter class="mt-2" :share="share" />
        <p class="neo-eyebrow m-0 mt-7">{{ __('Already done for you') }}</p>
        <ul class="m-0 mt-3 flex list-none flex-col gap-3 p-0">
          <li v-for="key in props.summary.already_done" :key="key" class="flex items-start gap-2.5 text-sm text-ink-gray-8">
            <span class="lucide-check mt-0.5 size-4 shrink-0 text-ink-green-7" aria-hidden="true" />
            {{ DONE[key]?.() }}
          </li>
        </ul>
      </template>
      <Button class="mt-auto w-full" variant="outline" size="md" :label="__('See the shop')" icon-right="lucide-external-link" :href="props.storeUrl" target="_blank" />
    </template>
  </NeoDrawer>
</template>
