<!-- //// Neoffice — added file (no upstream equivalent).
     A new shop (design board 03): nothing is created before the button, and leaving with something typed asks. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { Button, Combobox, TabButtons, TextInput } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import NeoTagPicker from './NeoTagPicker.vue'
import { errorMessage } from '../../data/errors'
import { count } from '../../data/format'
import { callShops } from '../../data/shops'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const NONE = 'none'

const props = defineProps({
  choices: { type: Object, default: null },
  products: { type: Number, default: 0 },
})
const emit = defineEmits(['created'])
const open = defineModel('open', { type: Boolean, required: true })

const blank = () => ({ title: '', domain: '', audience: 'everyone', groups: [], catalogue: 'all', price_list: NONE })
const form = reactive(blank())
const isDirty = computed(() => JSON.stringify(form) !== JSON.stringify(blank()))
const isBusiness = computed(() => form.audience === 'business')
const missing = computed(() => ({
  title: form.title.trim() ? '' : __('Give the shop a name.'),
  domain: form.domain.trim() ? '' : __("Write the shop's domain."),
  groups: !isBusiness.value || form.groups.length ? '' : __('A shop for businesses keeps at least one group.'),
}))
const isReady = computed(() => !Object.values(missing.value).some(Boolean))
const wasTried = ref(false)
const isSaving = ref(false)
const refusal = ref('')
watch(form, () => (refusal.value = ''))

const groupOptions = computed(() => (props.choices?.customer_groups ?? []).map((name) => ({ label: name, value: name })))
const publicPrice = computed(() => props.choices?.public_price_label ?? __('Public price'))
const listOptions = computed(() => [
  { label: publicPrice.value, value: NONE },
  ...(props.choices?.price_lists ?? []).map((list) => ({ label: list.name, value: list.name })),
])

const CATALOGUES = [
  {
    value: 'all',
    title: __('With all my products'),
    text: __('The {0} products are on sale from the opening. You take off the ones you do not want.', [count(props.products)]),
  },
  {
    value: 'chosen',
    title: __('Only the chosen products'),
    text: __('The shop opens empty. You choose the products to sell there.'),
  },
]

const initials = computed(() =>
  form.title.trim().split(/\s+/).filter(Boolean).slice(0, 2).map((word) => word[0].toUpperCase()).join(''),
)
const summary = computed(() => [
  [__('Address', null, 'A shop on the web'), form.domain.trim() || '—'],
  [__('Who can buy'), isBusiness.value ? form.groups.join(', ') || __('Businesses only') : __('Everyone')],
  [__('Catalogue', null, 'What a shop sells'), form.catalogue === 'all' ? __('{0} products', [count(props.products)]) : __('empty, to be chosen')],
  [__('Prices'), form.price_list === NONE ? publicPrice.value : form.price_list],
])

async function beforeClose() {
  if (!isDirty.value) return true
  return askConfirm({
    title: __('Discard this new shop?'),
    message: __('Nothing is created yet: what you typed will be lost.'),
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
}
async function cancel() {
  if (await beforeClose()) open.value = false
}

async function submit() {
  wasTried.value = true
  refusal.value = ''
  if (!isReady.value || isSaving.value) return
  isSaving.value = true
  const { data, error } = await callShops('create_shop', {
    title: form.title.trim(),
    domain: form.domain.trim(),
    audience: form.audience,
    catalogue: form.catalogue,
    price_list: form.price_list === NONE ? null : form.price_list,
    groups: JSON.stringify(isBusiness.value ? form.groups : []),
  })
  isSaving.value = false
  if (error) return (refusal.value = errorMessage(error))
  open.value = false
  emit('created', data)
}
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Creation')" :title="__('New shop')" :before-close="beforeClose">
    <form id="new-shop" @submit.prevent="submit">
      <p class="neo-eyebrow neo-section !mt-0">{{ __('Address', null, 'A shop on the web') }}</p>
      <div class="neo-field-grid neo-field-grid--stack">
        <label class="neo-help block">
          {{ __('Name') }} *
          <TextInput v-model="form.title" class="mt-1 w-full" autofocus :aria-invalid="wasTried && Boolean(missing.title)" />
          <span v-if="wasTried && missing.title" class="neo-error" role="alert">{{ missing.title }}</span>
        </label>
        <label class="neo-help block">
          {{ __('Domain') }} *
          <TextInput
            v-model="form.domain"
            class="mt-1 w-full"
            autocapitalize="off"
            spellcheck="false"
            :aria-invalid="wasTried && Boolean(missing.domain)"
          />
          <span v-if="wasTried && missing.domain" class="neo-error" role="alert">{{ missing.domain }}</span>
        </label>
      </div>
      <p v-if="refusal" class="neo-error" role="alert">{{ refusal }}</p>
      <p class="neo-note mt-2">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __("The domain must lead to your server. The shop's page says what to set at your registrar, and when it is done.") }}</span>
      </p>

      <p class="neo-eyebrow neo-section">{{ __('Who can buy') }}</p>
      <TabButtons
        v-model="form.audience"
        :options="[
          { label: __('Everyone'), value: 'everyone' },
          { label: __('Businesses only'), value: 'business' },
        ]"
      />
      <template v-if="isBusiness">
        <p class="neo-help mb-1 mt-3">{{ __('Admitted groups') }} *</p>
        <NeoTagPicker v-model="form.groups" class="max-w-sm" :options="groupOptions" :add-label="__('Admit a group')" />
        <p v-if="wasTried && missing.groups" class="neo-error" role="alert">{{ missing.groups }}</p>
      </template>

      <p id="new-shop-catalogue" class="neo-eyebrow neo-section">{{ __('Its catalogue') }}</p>
      <div class="neo-choices" role="radiogroup" aria-labelledby="new-shop-catalogue">
        <label v-for="choice in CATALOGUES" :key="choice.value" class="neo-choice">
          <input v-model="form.catalogue" type="radio" name="new-shop-catalogue" :value="choice.value" />
          <span class="min-w-0">
            <span class="neo-line__name block">{{ choice.title }}</span>
            <span class="neo-line__meta block">{{ choice.text }}</span>
          </span>
        </label>
      </div>

      <p class="neo-eyebrow neo-section">{{ __('Prices') }}</p>
      <label class="neo-help mb-1 block">{{ __('Price list') }}</label>
      <Combobox
        class="w-full max-w-xs"
        :options="listOptions"
        :model-value="form.price_list"
        :empty-text="__('No results')"
        @update:model-value="form.price_list = $event || NONE"
      />
    </form>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('What will be created') }}</p>
      <div class="mb-3 flex items-center gap-3 pe-8">
        <span class="neo-monogram" aria-hidden="true">{{ initials || '·' }}</span>
        <div class="min-w-0">
          <p class="neo-rail__title break-words">{{ form.title.trim() || __('New shop') }}</p>
          <p class="neo-line__meta m-0">{{ __('Shop') }}</p>
        </div>
      </div>
      <dl class="m-0">
        <div v-for="[label, value] in summary" :key="label" class="neo-row items-start justify-between">
          <dt class="text-ink-gray-6">{{ label }}</dt>
          <dd class="m-0 min-w-0 break-words text-end text-base-medium text-ink-gray-9">{{ value }}</dd>
        </div>
      </dl>
      <p class="neo-note mt-3">{{ __('It is born offline. You open it when it is ready.') }}</p>
      <div class="mt-auto flex flex-col gap-2 pt-4">
        <p v-if="isReady && !refusal" class="m-0 flex items-center gap-1 text-sm-semibold text-ink-green-7">
          <span class="lucide-check size-3.5" aria-hidden="true" />{{ __('Ready') }}
        </p>
        <Button variant="solid" theme="gray" size="md" type="submit" form="new-shop" :loading="isSaving" :label="__('Create the shop')">
          <template #suffix><kbd class="neo-key">↵</kbd></template>
        </Button>
        <Button variant="outline" size="md" :label="__('Cancel')" @click="cancel">
          <template #suffix><kbd class="neo-key">Esc</kbd></template>
        </Button>
      </div>
    </template>
  </NeoDrawer>
</template>
