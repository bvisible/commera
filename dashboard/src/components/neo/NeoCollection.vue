<!-- //// Neoffice — added file (no upstream equivalent).
     A delivery option that costs nothing: sent, or collected in store at a place the merchant chooses. Saved as chosen; the
     place's address, hours and instructions are set under Pickup locations. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Select } from 'frappe-ui'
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
const answers = ref(0)

watch(
  () => props.option.name,
  async (name) => {
    read.value = null
    const data = await call('get_delivery_option_collection', { name })
    if (name === props.option.name) read.value = data
  },
  { immediate: true },
)

// One disabled in the ERP is no choice any more.
const mayOpenAgain = computed(() => read.value.places.some(({ value }) => value === read.value.place))
const choices = computed(() => collectionChoices(read.value?.places ?? []))

async function choose(place) {
  const { name } = props.option
  isSaving.value = true
  emit('saving')
  const data = await call('save_delivery_option_collection', { name, place })
  isSaving.value = false
  if (data && name === props.option.name) read.value = data
  // Drawn again, the list shows what is saved: refused, it kept the place just chosen, and choosing it again did nothing.
  answers.value += 1
  if (data) await props.reload()
  emit('saved', Boolean(data))
}
</script>

<template>
  <div v-if="read?.is_asked" class="mb-6">
    <Select
      :key="answers"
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
    <div v-if="read.place && !read.takes_pickups" class="neo-note neo-note--warn neo-note--act mt-3" data-place-closed>
      <p>{{ __('This place takes no pickups any more: the buyers cannot choose it.') }}</p>
      <Button
        v-if="!props.disabled && mayOpenAgain"
        variant="outline"
        size="sm"
        :label="__('Open it again')"
        :loading="isSaving"
        @click="choose(read.place)"
      />
    </div>
    <p v-if="read.left_open" class="neo-note mt-3" data-place-left-open>
      <span>
        {{ __('{0} still takes pickups: the buyers can choose it.', [read.left_open]) }}
        <a class="neo-textlink" href="/commera/settings/pickup">{{ __('Pickup locations') }}</a>
      </span>
    </p>
    <p v-if="read.place && read.takes_pickups" class="neo-help mt-2">
      {{ __('This option is no longer offered as a delivery: the buyers choose the place at checkout.') }}
      <a class="neo-textlink" href="/commera/settings/pickup">{{ __('Address, hours and instructions') }}</a>
    </p>
  </div>
</template>
