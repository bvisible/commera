<!-- //// Neoffice — added file (no upstream equivalent).
     A delivery option that costs nothing: sent, or collected in store at a place the merchant chooses. Saved as chosen; the
     place's address, hours and instructions are set under Pickup locations. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Select } from 'frappe-ui'
import { createAdminCaller } from '../../data/adminCaller'
import { addressOf, collectionChoices } from '../../data/collection'
import { __ } from '../../data/translation'

const props = defineProps({
  option: { type: Object, required: true },
  disabled: { type: Boolean, default: false },
  // Called, not announced: the window may be closed before the answer is saved, and the list behind it still changes.
  reload: { type: Function, required: true },
})
const emit = defineEmits(['saving', 'saved'])

const { call } = createAdminCaller('neo_delivery_options.')
const read = ref(null)
const isSaving = ref(false)

watch(
  () => props.option.name,
  async (name) => {
    read.value = null
    const data = await call('get_delivery_option_collection', { name })
    if (name === props.option.name) read.value = data
  },
  { immediate: true },
)

const choices = computed(() => collectionChoices(read.value?.places ?? []))

async function choose(place) {
  isSaving.value = true
  emit('saving')
  const data = await call('save_delivery_option_collection', { name: props.option.name, place })
  isSaving.value = false
  // Refused, the list shows what is saved.
  read.value = data ?? { ...read.value }
  if (data) await props.reload()
  emit('saved', Boolean(data))
}
</script>

<template>
  <div v-if="read?.is_asked" class="mb-6">
    <Select
      :key="read.place"
      variant="outline"
      class="w-full"
      :label="__('How the buyers get their order')"
      :options="choices"
      :placeholder="__('Choose')"
      :model-value="read.place"
      :disabled="props.disabled || isSaving"
      @update:model-value="choose"
    />
    <p v-if="read.place" class="neo-help mt-2">{{ addressOf(read.places, read.place) }}</p>
    <p v-if="read.place" class="neo-help mt-2">
      {{ __('This option is no longer offered as a delivery: the buyers choose the place at checkout.') }}
      <a class="neo-textlink" href="/commera/settings/pickup">{{ __('Address, hours and instructions') }}</a>
    </p>
  </div>
</template>
