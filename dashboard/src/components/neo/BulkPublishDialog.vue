<!-- //// Neoffice — added file (no upstream equivalent).
     « Publish these products? » (design board 26): what is ready, what stays aside and why, what Google would like, and the
     shops they go to. -->
<script setup>
import { computed, ref, watch } from 'vue'
import NeoQuestion from './NeoQuestion.vue'
import { callBulk } from '../../data/bulkProducts'
import { errorMessage } from '../../data/errors'
import { productRoute } from '../../ia/routes'
import { tickedText } from '../product/bulkProducts'
import { __ } from '../../data/translation'

const props = defineProps({
  items: { type: Array, required: true },
  start: { type: Function, required: true },
})
const open = defineModel('open', { type: Boolean, required: true })

const preview = ref(null)
const ticked = ref([])
const refusal = ref('')
const isSending = ref(false)

watch(
  open,
  async (isOpen) => {
    if (!isOpen) return
    preview.value = null
    refusal.value = ''
    const { data, error } = await callBulk('preview_publish', { item_codes: props.items })
    if (error) {
      refusal.value = errorMessage(error)
      return
    }
    preview.value = data
    ticked.value = data.shops.filter((shop) => shop.already_in).map((shop) => shop.shop)
  },
  { immediate: true },
)

const ready = computed(() => preview.value?.ready ?? 0)
const shops = computed(() => preview.value?.shops ?? [])
const action = computed(() => {
  if (!ready.value) return __('Publish')
  return ready.value === 1 ? __('Publish 1 product') : __('Publish {0} products', [ready.value])
})
// Several shops: a product nobody sells would be published nowhere.
const needsShop = computed(() => shops.value.length > 1 && !ticked.value.length)

// Some of the products are there: left ticked, the others join them; unticked, all of them leave.
function noteOf({ already_in: inside }) {
  if (!inside || inside === ready.value) return ''
  return __('{0} of the {1} are there', [inside, ready.value])
}

async function submit() {
  isSending.value = true
  refusal.value = ''
  const values = {}
  if (shops.value.length > 1) {
    values.add_shops = shops.value.filter((shop) => ticked.value.includes(shop.shop) && shop.already_in < ready.value).map((shop) => shop.shop)
    values.remove_shops = shops.value.filter((shop) => !ticked.value.includes(shop.shop) && shop.already_in).map((shop) => shop.shop)
  }
  const error = await props.start('publish', props.items, values)
  isSending.value = false
  if (error) refusal.value = errorMessage(error)
  else open.value = false
}
</script>

<template>
  <NeoQuestion
    v-model:open="open"
    :eyebrow="tickedText(props.items.length)"
    :title="props.items.length === 1 ? __('Publish this product?') : __('Publish these products?')"
    :action="action"
    :loading="isSending"
    :disabled="!ready || needsShop"
    @submit="submit"
  >
    <template v-if="preview">
      <ul class="neo-says">
        <li v-if="ready">
          <span class="lucide-circle-check size-5 text-ink-green-7" aria-hidden="true" />
          <div class="min-w-0 flex-1">
            <p class="neo-line__name m-0">{{ ready === 1 ? __('1 is ready') : __('{0} are ready', [ready]) }}</p>
            <p class="neo-line__meta m-0">{{ __('A price, and at least one variant to sell.') }}</p>
          </div>
        </li>
        <li v-for="row in preview.aside" :key="row.item">
          <span class="lucide-circle-alert size-5 text-ink-red-7" aria-hidden="true" />
          <div class="min-w-0 flex-1">
            <p class="neo-line__name m-0 break-words">{{ __('Stays aside: {0}', [row.title]) }}</p>
            <p class="neo-line__meta m-0">{{ row.reason }}</p>
          </div>
          <RouterLink v-if="row.fix" :to="productRoute(row.item)" class="neo-link shrink-0 text-sm-semibold">
            {{ row.fix === 'price' ? __('Add the price') : __('Add a variant') }}
          </RouterLink>
        </li>
        <li v-if="preview.to_complete">
          <span class="lucide-info size-5 text-ink-gray-5" aria-hidden="true" />
          <div class="min-w-0 flex-1">
            <p class="neo-line__name m-0">
              {{ preview.for_google
                ? preview.to_complete === 1 ? __('1 has points to complete for Google') : __('{0} have points to complete for Google', [preview.to_complete])
                : preview.to_complete === 1 ? __('1 has points to complete') : __('{0} have points to complete', [preview.to_complete]) }}
            </p>
            <p class="neo-line__meta m-0">{{ __('They go online all the same. You find them under « To complete ».') }}</p>
          </div>
        </li>
      </ul>
      <template v-if="shops.length > 1 && ready">
        <p class="neo-eyebrow mb-1 mt-5">{{ __('In which shops') }}</p>
        <label v-for="shop in shops" :key="shop.shop" class="neo-check neo-check--wide">
          <input v-model="ticked" type="checkbox" :value="shop.shop" :disabled="isSending" />
          <span class="neo-line__name min-w-0 flex-1 break-words">{{ shop.title }}</span>
          <span class="neo-line__meta shrink-0">{{ noteOf(shop) }}</span>
        </label>
      </template>
    </template>
    <div v-else-if="!refusal" class="grid h-24 place-content-center text-ink-gray-5" role="status">
      <span class="lucide-loader-circle size-5 animate-spin" aria-hidden="true" />
      <span class="sr-only">{{ __('Loading') }}</span>
    </div>
    <template #foot>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
      <p v-else-if="preview && ready && needsShop" class="neo-line__meta m-0">{{ __('Tick a shop') }}</p>
    </template>
  </NeoQuestion>
</template>
