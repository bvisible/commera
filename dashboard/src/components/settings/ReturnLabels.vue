<!-- //// Neoffice — added file (no upstream equivalent). Settings → Returns → Return label (design board 12/m1): the label of a
     return the shop pays, then the one of a return its customer pays, which takes a licence of its own from Swiss Post. -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { TextInput, useFileUpload } from 'frappe-ui'
import { trySubmit, useAdminAction } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { __ } from '../../data/translation'
import { settings } from '../../ia/settings'
import { isPdf } from './returnSettings'

const props = defineProps({
  page: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  // What the server refused of the last choice.
  said: { type: String, default: '' },
  store: { type: Function, required: true },
  refuse: { type: Function, required: true },
})
const emit = defineEmits(['uploading'])

const kind = ref('')
const buyerKind = ref('')
const showKept = () => {
  kind.value = props.page.label.kind
  buyerKind.value = props.page.buyer_label.kind
}
watch(() => props.page, showKept, { immediate: true })
const file = computed(() => props.page.label.file)
const canLink = computed(() => props.page.label.swiss_post_linked)

// A refused choice leaves the screen: what the server keeps is shown again.
async function choose(patch) {
  const isKept = await props.store('label', patch)
  if (!isKept) showKept()
  return isKept
}

const { upload } = useFileUpload()
const fileInput = ref(null)

// « My label » is nothing without its file: choosing it asks for one first.
function chooseOwn(event) {
  if (file.value) return
  event.preventDefault()
  fileInput.value.click()
}

async function sendFile(event) {
  const chosen = event.target.files?.[0]
  event.target.value = ''
  if (!chosen) return
  if (!isPdf(chosen)) return props.refuse('label', __('This file is not a PDF.'))
  emit('uploading', true)
  try {
    const { name } = await upload(chosen, { private: true })
    await choose({ label_kind: 'own', label_file: { name } })
  } catch (error) {
    props.refuse('label', errorMessage(error))
  } finally {
    emit('uploading', false)
  }
}

// ---- The label the customer pays: nothing is kept before its licence is written ----

const saveLicence = useAdminAction('swiss_post.save_return_licence', { quiet: true })
const licence = ref('')
watch(() => props.page.buyer_label.licence, (kept) => (licence.value = kept ?? ''), { immediate: true })
const licenceField = ref(null)

async function chooseCounter() {
  props.refuse('', '')
  if (props.page.buyer_label.licence) return choose({ buyer_label_kind: 'swiss_post' })
  await nextTick()
  licenceField.value?.focus()
}

async function writeLicence(event) {
  const typed = String(event.target.value ?? '').trim()
  if (!typed) return void (licence.value = event.target.value = props.page.buyer_label.licence ?? '')
  if (typed === props.page.buyer_label.licence) return
  props.refuse('', '')
  if (await trySubmit(saveLicence, { licence: typed })) {
    licence.value = saveLicence.data.licence
    // « None » pressed meanwhile stands.
    if (buyerKind.value === 'swiss_post') await choose({ buyer_label_kind: 'swiss_post' })
  } else props.refuse('label', errorMessage(saveLicence.error))
}
</script>

<template>
  <section class="py-3.5" aria-labelledby="return-label">
    <p id="return-label" class="text-base-medium text-ink-gray-8">{{ __('Return label') }}</p>
    <p class="mt-1 text-base leading-5 text-ink-gray-6">{{ __('The customer receives it with your answer.') }}</p>

    <p id="return-label-shop" class="mt-4 text-sm font-semibold text-ink-gray-7">{{ __('When you pay for the return') }}</p>
    <div class="mt-2 grid gap-2" role="radiogroup" aria-labelledby="return-label-shop">
      <label v-if="page.label.swiss_post_offered" class="neo-choice">
        <input v-model="kind" type="radio" name="return-label" value="swiss_post" :disabled="busy || !canLink" @change="choose({ label_kind: 'swiss_post' })" />
        <span class="min-w-0 flex-1">
          <span class="neo-line__name block">{{ __('Swiss Post, free for the customer') }}</span>
          <span class="neo-line__meta block">{{ __('Swiss Post only charges you for the parcels that come back.') }}</span>
          <span v-if="canLink" class="mt-2 flex items-center gap-1.5 text-sm text-ink-green-7">
            <span class="lucide-circle-check size-[15px] shrink-0" aria-hidden="true" />{{ __('Linked with your parcel account') }}
          </span>
          <button v-else type="button" class="neo-textlink mt-2 block" @click.prevent="settings.tab = 'shipping'">
            {{ __('Link your Swiss Post account first, in Settings → Shipping.') }}
          </button>
        </span>
      </label>
      <label class="neo-choice">
        <input v-model="kind" type="radio" name="return-label" value="own" :disabled="busy" @click="chooseOwn" @change="choose({ label_kind: 'own' })" />
        <span class="min-w-0 flex-1">
          <span class="neo-line__name block">{{ __('My label', null, 'Return label') }}</span>
          <span class="neo-line__meta block">{{ __('A PDF you already have, sent to each customer.') }}</span>
          <span v-if="file" class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
            <a :href="file.url" target="_blank" rel="noopener" class="inline-flex min-w-0 items-center gap-1.5 text-ink-gray-8 underline underline-offset-2">
              <span class="lucide-file-text size-[15px] shrink-0" aria-hidden="true" /><span class="min-w-0 break-all">{{ file.name }}</span>
            </a>
            <button type="button" class="neo-textlink" :disabled="busy" @click.prevent="fileInput.click()">{{ __('Replace the file') }}</button>
          </span>
        </span>
      </label>
      <label class="neo-choice">
        <input v-model="kind" type="radio" name="return-label" value="none" :disabled="busy" @change="choose({ label_kind: 'none' })" />
        <span class="min-w-0 flex-1">
          <span class="neo-line__name block">{{ __('None', null, 'Return label') }}</span>
          <span class="neo-line__meta block">{{ __('The customer pays the postage and keeps the receipt. You pay it back with the item.') }}</span>
        </span>
      </label>
    </div>
    <input ref="fileInput" type="file" accept="application/pdf,.pdf" class="hidden" @change="sendFile" />

    <template v-if="page.label.swiss_post_offered">
      <p id="return-label-customer" class="mt-4 text-sm font-semibold text-ink-gray-7">{{ __('When the customer pays for the return') }}</p>
      <div class="mt-2 grid gap-2" role="radiogroup" aria-labelledby="return-label-customer">
        <div class="neo-choice">
          <input id="return-label-counter" v-model="buyerKind" type="radio" name="buyer-label" value="swiss_post" :disabled="busy || !canLink" @change="chooseCounter" />
          <span class="min-w-0 flex-1">
            <label for="return-label-counter" class="block cursor-pointer">
              <span class="neo-line__name block">{{ __('Swiss Post, to pay at the counter') }}</span>
              <span class="neo-line__meta block">{{ __('The label is ready. The customer pays when dropping the parcel off, {0} less than the usual price.', ['CHF 1.50']) }}</span>
            </label>
            <span v-if="buyerKind === 'swiss_post'" class="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <TextInput
                ref="licenceField"
                :model-value="licence"
                class="w-40"
                placeholder="99.01.000567"
                autocomplete="off"
                :aria-label="__('Your licence for paid returns')"
                :disabled="busy || saveLicence.loading"
                @change="writeLicence"
              />
              <span class="neo-line__meta min-w-0 flex-[1_1_12rem]">{{ __('Your licence for paid returns. Swiss Post gives it to your company.') }}</span>
              <span v-if="page.buyer_label.kind !== 'swiss_post'" class="w-full text-sm text-ink-amber-7">{{ __('Not in use yet: write the licence first.') }}</span>
            </span>
            <button v-if="!canLink" type="button" class="neo-textlink mt-2 block" @click="settings.tab = 'shipping'">
              {{ __('Link your Swiss Post account first, in Settings → Shipping.') }}
            </button>
          </span>
        </div>
        <label class="neo-choice">
          <input v-model="buyerKind" type="radio" name="buyer-label" value="none" :disabled="busy" @change="choose({ buyer_label_kind: 'none' })" />
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block">{{ __('None', null, 'Return label') }}</span>
            <span class="neo-line__meta block">{{ __('The customer stamps the parcel, with the return slip.') }}</span>
          </span>
        </label>
      </div>
    </template>
    <p v-if="said" class="neo-error" role="alert">{{ said }}</p>
  </section>
</template>
