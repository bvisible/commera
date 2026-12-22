<!-- //// Neoffice — added file (no upstream equivalent).
     « In which shops? » (design board 06): puts the ticked products in shops, or takes them off. Each shop says how many of
     them it already sells; one with nothing left to change cannot be ticked. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { TabButtons, toast } from 'frappe-ui'
import NeoQuestion from './NeoQuestion.vue'
import { callListings } from '../../data/shopListings'
import { errorMessage } from '../../data/errors'
import { __ } from '../../data/translation'

const props = defineProps({ items: { type: Array, required: true } })
const emit = defineEmits(['changed'])
const open = defineModel('open', { type: Boolean, required: true })

const status = ref(null)
const mode = ref('add')
const ticked = ref([])
const refusal = ref('')
const isSaving = ref(false)

watch(
  open,
  async (isOpen) => {
    if (!isOpen) return
    status.value = null
    mode.value = 'add'
    ticked.value = []
    refusal.value = ''
    const { data, error } = await callListings('get_shop_listing_status', { item_codes: props.items })
    if (data) status.value = data
    else refusal.value = errorMessage(error)
  },
  { immediate: true },
)
watch(mode, () => {
  ticked.value = []
  refusal.value = ''
})

const total = computed(() => status.value?.selected ?? props.items.length)
const eyebrow = computed(() => (total.value === 1 ? __('1 product ticked') : __('{0} products ticked', [total.value])))
const rows = computed(() =>
  (status.value?.shops ?? []).map((shop) => {
    const settled = shop.already_in === (mode.value === 'add' ? total.value : 0)
    return { ...shop, settled, isTicked: settled ? mode.value === 'add' : ticked.value.includes(shop.shop), note: noteOf(shop) }
  }),
)
function noteOf({ already_in: inside }) {
  if (total.value === 1) return inside ? __('already sold there') : __('not sold there')
  if (inside === total.value) return __('all {0} are there already', [total.value])
  return inside ? __('{0} of the {1} are there', [inside, total.value]) : __('none of the {0}', [total.value])
}

function toggle(shop) {
  refusal.value = ''
  ticked.value = ticked.value.includes(shop) ? ticked.value.filter((name) => name !== shop) : [...ticked.value, shop]
}

const action = computed(() => {
  if (mode.value === 'add') return ticked.value.length > 1 ? __('Add to the shops') : __('Add to the shop')
  return ticked.value.length > 1 ? __('Take off the shops') : __('Take off the shop')
})

async function submit() {
  isSaving.value = true
  refusal.value = ''
  const method = mode.value === 'add' ? 'add_products_to_shops' : 'remove_products_from_shops'
  const { data, error } = await callListings(method, { item_codes: props.items, shops: ticked.value })
  isSaving.value = false
  if (error) {
    refusal.value = errorMessage(error)
    return
  }
  const { changed } = data
  toast.success(changed === 1 ? __('1 product changed') : __('{0} products changed', [changed]))
  open.value = false
  emit('changed')
}
</script>

<template>
  <NeoQuestion
    v-model:open="open"
    :eyebrow="eyebrow"
    :title="__('In which shops?')"
    :action="action"
    :loading="isSaving"
    :disabled="!ticked.length"
    @submit="submit"
  >
    <TabButtons
      v-model="mode"
      :options="[
        { label: __('Add'), value: 'add' },
        { label: __('Take off'), value: 'remove' },
      ]"
    />
    <div v-if="status" class="neo-question__list mt-3">
      <label v-for="row in rows" :key="row.shop" class="neo-check neo-check--wide">
        <input type="checkbox" :checked="row.isTicked" :disabled="row.settled || isSaving" @change="toggle(row.shop)" />
        <span class="neo-line__name min-w-0 flex-1 break-words">{{ row.title }}</span>
        <span class="neo-line__meta shrink-0">{{ row.note }}</span>
      </label>
    </div>
    <div v-else-if="!refusal" class="mt-3 grid h-24 place-content-center text-ink-gray-5" role="status">
      <span class="lucide-loader-circle size-5 animate-spin" aria-hidden="true" />
      <span class="sr-only">{{ __('Loading') }}</span>
    </div>
    <template #foot>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
      <p v-else-if="ticked.length" class="m-0 flex items-center gap-1 text-sm-semibold text-ink-green-7">
        <span class="lucide-check size-3.5" aria-hidden="true" />{{ __('Ready') }}
      </p>
      <p v-else class="neo-line__meta m-0">{{ __('Tick a shop') }}</p>
    </template>
  </NeoQuestion>
</template>
