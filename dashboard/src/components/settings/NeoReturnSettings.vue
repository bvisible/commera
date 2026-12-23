<!-- //// Neoffice — added file (no upstream equivalent). The buyers' return requests: the delay and the reasons.
     Nothing is offered before the merchant chooses the delay: the switch waits for it (design board m12). -->
<script setup>
import { computed, ref, watch } from 'vue'
import { SettingsRow, Switch, TextInput, toast } from 'frappe-ui'
import { trySubmit, useAdminAction, useAdminRead } from '../../data/api'
import { __ } from '../../data/translation'
import { addReason, saveAnswerFor } from './returnSettings'

const props = defineProps({
  active: { type: Boolean, default: false },
})

const read = useAdminRead('return_requests.get_return_settings', { immediate: false })
const save = useAdminAction('return_requests.save_return_settings')
const saved = ref(null)
// The switch is on, and the delay it needs is not there yet.
const waitsForDays = ref(false)
const daysField = ref(null)
const reason = ref('')

watch(
  () => props.active,
  (isActive) => {
    if (isActive && !read.isFinished) read.reload()
  },
  { immediate: true },
)
watch(
  () => read.data,
  (data) => data && (saved.value = data),
  { immediate: true },
)

const accepts = computed(() => Boolean(saved.value?.accepts) || waitsForDays.value)
const reasons = computed(() => (saved.value?.reasons ?? []).map((row) => row.label))

async function store(patch) {
  const ok = await trySubmit(save, patch)
  if (ok) {
    saved.value = save.data
    waitsForDays.value = false
    toast.success(saveAnswerFor(patch))
  } else {
    // A refused value leaves the field: what is kept on the server is shown again.
    saved.value = { ...saved.value }
  }
  return ok
}

function toggle(on) {
  if (on && !saved.value.days) {
    waitsForDays.value = true
    daysField.value?.focus()
    return
  }
  if (!on && waitsForDays.value) waitsForDays.value = false
  else store({ accepts: on ? 1 : 0 })
}

function saveDays(event) {
  const days = Number(event.target.value)
  store(waitsForDays.value ? { accepts: 1, days } : { days }).then((ok) => {
    if (!ok) event.target.value = saved.value.days || ''
  })
}

function add() {
  const list = addReason(reasons.value, reason.value)
  reason.value = ''
  if (list) store({ reasons: JSON.stringify(list) })
}

const remove = (label) => store({ reasons: JSON.stringify(reasons.value.filter((row) => row !== label)) })
</script>

<template>
  <div v-if="saved" class="divide-y divide-outline-gray-1 pt-5">
    <h3 class="pb-2 text-base font-medium text-ink-gray-8">{{ __('Returns') }}</h3>

    <SettingsRow
      :title="__('Let buyers ask for a return online')"
      :description="__('A button in the buyer\'s order. You accept or refuse each request.')"
    >
      <Switch size="sm" :model-value="accepts" :disabled="save.loading" @update:model-value="toggle" />
    </SettingsRow>

    <SettingsRow
      :title="__('Time to return')"
      :description="
        waitsForDays
          ? __('Choose how many days your customers have. The button appears once this is saved.')
          : __('It runs from the day the parcel is delivered.')
      "
    >
      <TextInput
        ref="daysField"
        :model-value="saved.days || ''"
        class="w-full sm:w-40"
        type="number"
        min="1"
        :aria-label="__('Time to return')"
        :disabled="save.loading"
        @change="saveDays"
      >
        <template #suffix><span class="text-base text-ink-gray-6">{{ __('days') }}</span></template>
      </TextInput>
    </SettingsRow>

    <div v-if="saved.accepts" class="py-3">
      <p id="return-reasons" class="text-base font-medium text-ink-gray-8">{{ __('Reasons offered') }}</p>
      <p class="mt-1 text-p-sm text-ink-gray-6">{{ __('The buyer picks one for each item.') }}</p>
      <div class="neo-tagfield mt-2">
        <span v-for="label in reasons" :key="label" class="neo-tag">
          {{ label }}
          <button
            type="button"
            class="neo-tag__cross"
            :disabled="save.loading"
            :aria-label="__('Remove {0}', [label])"
            @click="remove(label)"
          >
            <span class="lucide-x size-3" aria-hidden="true" />
          </button>
        </span>
        <input
          v-model="reason"
          class="neo-tagfield__input"
          aria-labelledby="return-reasons"
          maxlength="140"
          :placeholder="reasons.length ? '' : __('Damaged on arrival')"
          @keydown.enter.prevent="add"
          @blur="add"
        />
        <button type="button" class="neo-tagfield__add" :disabled="save.loading" :aria-label="__('Add a reason')" @click="add">
          <span class="lucide-plus size-4" aria-hidden="true" />
        </button>
      </div>
    </div>
  </div>
</template>
