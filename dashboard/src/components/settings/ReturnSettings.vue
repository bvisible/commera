<!-- //// Neoffice — added file (no upstream equivalent). Settings → Returns (design boards 11/m1, 11/m2, 12/m1 and 12/m2): what
     customers may send back, for how long, who pays, with which label, and the sheet slipped into each parcel. Nothing is
     offered before the delay is chosen. -->
<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { Button, Select, SettingsBody, SettingsRow, Switch, TextInput, toast } from 'frappe-ui'
import EmptyState from '../EmptyState.vue'
import ReturnLabels from './ReturnLabels.vue'
import ReturnSheet from './ReturnSheet.vue'
import SettingsPanelHeader from './SettingsPanelHeader.vue'
import SettingsSkeleton from './SettingsSkeleton.vue'
import { trySubmit, useAdminAction, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { __ } from '../../data/translation'
import { settings } from '../../ia/settings'
import { addReason, changeReason, isKnown, LEAVES, OFFERS, PAYERS, removeReason, saveAnswerFor } from './returnSettings'

const props = defineProps({
  active: { type: Boolean, default: false },
})

const read = useAdminRead('return_requests.get_return_settings', { immediate: false, quiet: true })
const save = useAdminAction('return_requests.save_return_settings', { quiet: true })
const page = ref(null)
// The field the server refused, with its words.
const refusal = reactive({ field: '', text: '' })
// The switch is on, and the delay it needs is not there yet.
const waitsForDays = ref(false)
const daysField = ref(null)
const isUploading = ref(false)

// Read again on each visit: the parcel account and the shop's address are set on other pages.
watch(() => props.active, (isActive) => isActive && read.reload(), { immediate: true })
watch(() => read.data, (data) => data && (page.value = data), { immediate: true })

const accepts = computed(() => Boolean(page.value.accepts) || waitsForDays.value)
const isBusy = computed(() => save.loading || isUploading.value)
const saidOf = (field) => (refusal.field === field ? refusal.text : '')
const refuse = (field, text) => Object.assign(refusal, { field, text })

async function store(field, patch) {
  refuse('', '')
  const isSaved = await trySubmit(save, patch)
  if (isSaved) {
    page.value = save.data
    waitsForDays.value = false
    toast.success(saveAnswerFor(patch))
  } else refuse(field, errorMessage(save.error))
  return isSaved
}

function toggle(on) {
  if (on && !page.value.days) {
    waitsForDays.value = true
    daysField.value?.focus()
    return
  }
  if (!on && waitsForDays.value) waitsForDays.value = false
  else store('accepts', { accepts: on ? 1 : 0 })
}

async function saveDays(event) {
  const field = event.target
  const days = Number(field.value)
  if (!(await store('days', waitsForDays.value ? { accepts: 1, days } : { days }))) field.value = page.value.days || ''
}

// ---- The reasons ----

const reasons = computed(() => page.value.reasons)
const isAdding = ref(false)
const typed = ref('')
const reasonField = ref(null)
const storeReasons = (list) => store('reasons', { reasons: JSON.stringify(list) })

async function startReason() {
  refuse('', '')
  isAdding.value = true
  await nextTick()
  reasonField.value?.focus()
}

function endReason() {
  isAdding.value = false
  typed.value = ''
}

async function add() {
  if (!isAdding.value || isBusy.value) return
  const list = addReason(reasons.value, typed.value)
  if (list) return (await storeReasons(list)) && endReason()
  if (typed.value.trim() && isKnown(reasons.value, typed.value)) refuse('reasons', __('This reason is already in the list.'))
  else endReason()
}
</script>

<template>
  <SettingsPanelHeader :title="__('Returns')" :description="__('What your customers can send back, and how.')" />

  <SettingsBody v-scroll-fade>
    <EmptyState v-if="read.error && !page" compact icon="lucide-triangle-alert" :title="__('This could not be loaded')" :description="errorMessage(read.error)">
      <Button :label="__('Try again')" variant="subtle" theme="gray" @click="read.reload()" />
    </EmptyState>

    <SettingsSkeleton v-else-if="!page" :rows="6" />

    <div v-else class="divide-y divide-outline-gray-1">
      <div>
        <SettingsRow
          :title="__('Let buyers ask for a return online')"
          :description="__('A button in the order and on the after-sales page. You accept or refuse each request.')"
        >
          <Switch size="sm" :model-value="accepts" :disabled="isBusy" @update:model-value="toggle" />
        </SettingsRow>
        <p v-if="saidOf('accepts')" class="neo-error m-0 pb-3.5" role="alert">{{ saidOf('accepts') }}</p>
      </div>

      <SettingsRow
        :title="__('Time to return')"
        :description="
          waitsForDays
            ? __('Choose how many days your customers have. The button appears once this is saved.')
            : __('It runs from the day the parcel is delivered.')
        "
      >
        <div class="w-full sm:w-44">
          <TextInput
            ref="daysField"
            :model-value="page.days || ''"
            class="w-full"
            type="number"
            inputmode="numeric"
            min="1"
            :aria-label="__('Time to return')"
            :disabled="isBusy"
            @change="saveDays"
          >
            <template #suffix><span class="text-base text-ink-gray-6">{{ __('days') }}</span></template>
          </TextInput>
          <p v-if="saidOf('days')" class="neo-error" role="alert">{{ saidOf('days') }}</p>
        </div>
      </SettingsRow>

      <template v-if="page.accepts">
        <section class="neo-set py-3.5" aria-labelledby="return-reasons">
          <p id="return-reasons" class="text-base-medium text-ink-gray-8">{{ __('Reasons offered') }}</p>
          <p class="mt-1 text-base leading-5 text-ink-gray-6">{{ __('For each one, what the customer may ask for and who pays for the parcel back.') }}</p>
          <div class="neo-reasons mt-3" role="table" aria-labelledby="return-reasons">
            <div class="neo-reasons__row neo-reasons__head" role="row">
              <span role="columnheader">{{ __('Reason', null, 'Return') }}</span>
              <span role="columnheader">{{ __('The customer may ask for') }}</span>
              <span role="columnheader">{{ __('Return paid by') }}</span>
              <span role="columnheader"><span class="sr-only">{{ __('Remove') }}</span></span>
            </div>
            <div v-for="(reason, index) in reasons" :key="reason.name ?? reason.label" class="neo-reasons__row" role="row">
              <span role="cell" class="neo-reasons__name text-base-medium text-ink-gray-8">{{ reason.label }}</span>
              <span role="cell" class="neo-reasons__offers">
                <Select
                  class="w-full"
                  :aria-label="[__('The customer may ask for'), reason.label].join(' · ')"
                  :model-value="reason.offers"
                  :options="OFFERS"
                  :disabled="isBusy"
                  @update:model-value="storeReasons(changeReason(reasons, index, { offers: $event }))"
                />
              </span>
              <span class="neo-reasons__said" aria-hidden="true">{{ __('Return paid by') }}</span>
              <span role="cell" class="neo-reasons__payer">
                <Select
                  class="w-full"
                  :aria-label="[__('Return paid by'), reason.label].join(' · ')"
                  :model-value="reason.paid_by"
                  :options="PAYERS"
                  :disabled="isBusy"
                  @update:model-value="storeReasons(changeReason(reasons, index, { paid_by: $event }))"
                />
              </span>
              <span role="cell" class="neo-reasons__cross">
                <Button variant="ghost" icon="lucide-x" :label="__('Remove {0}', [reason.label])" :disabled="isBusy" @click="storeReasons(removeReason(reasons, index))" />
              </span>
            </div>
            <div class="neo-reasons__foot" role="row">
              <span role="cell" class="block">
                <Button v-if="!isAdding" variant="ghost" icon-left="lucide-plus" :label="__('Add a reason')" :disabled="isBusy" @click="startReason" />
                <TextInput
                  v-else
                  ref="reasonField"
                  v-model="typed"
                  class="w-full"
                  maxlength="140"
                  :aria-label="__('Add a reason')"
                  :placeholder="__('Damaged on arrival')"
                  :disabled="isBusy"
                  @keydown.enter.prevent="add"
                  @keydown.esc.stop.prevent="endReason"
                  @blur="add"
                />
              </span>
            </div>
          </div>
          <p v-if="saidOf('reasons')" class="neo-error" role="alert">{{ saidOf('reasons') }}</p>
        </section>

        <ReturnLabels :page="page" :busy="isBusy" :said="saidOf('label')" :store="store" :refuse="refuse" @uploading="isUploading = $event" />
        <ReturnSheet :page="page" :busy="isBusy" :said="saidOf('sheet')" :store="store" />

        <SettingsRow :title="__('The exchanged item leaves')" :description="__('It is reserved as soon as you accept.')">
          <div class="w-full sm:w-60">
            <Select
              class="w-full"
              :aria-label="__('The exchanged item leaves')"
              :model-value="page.exchange_leaves"
              :options="LEAVES"
              :disabled="isBusy"
              @update:model-value="store('exchange_leaves', { exchange_leaves: $event })"
            />
            <p v-if="saidOf('exchange_leaves')" class="neo-error" role="alert">{{ saidOf('exchange_leaves') }}</p>
          </div>
        </SettingsRow>

        <div>
          <SettingsRow :title="__('Bring back to the shop')">
            <template #description>
              <template v-if="page.in_store.address">{{ __('Offered to the customer, free of charge: {0}.', [page.in_store.address]) }}</template>
              <template v-else>
                {{ __('Offered to the customer, free of charge, once the shop has an address.') }}
                <button type="button" class="neo-textlink" @click="settings.tab = 'general'">{{ __('Write it in Settings → General.') }}</button>
              </template>
            </template>
            <Switch
              size="sm"
              :aria-label="__('Bring back to the shop')"
              :model-value="page.in_store.on && Boolean(page.in_store.address)"
              :disabled="isBusy || !page.in_store.address"
              @update:model-value="store('in_store', { in_store: $event ? 1 : 0 })"
            />
          </SettingsRow>
          <p v-if="saidOf('in_store')" class="neo-error m-0 pb-3.5" role="alert">{{ saidOf('in_store') }}</p>
        </div>
      </template>
    </div>
  </SettingsBody>
</template>
