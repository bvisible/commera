<!-- //// Neoffice — added file (no upstream equivalent).
     Give or change a customer's API access (design board 09). Nothing is written before the button; leaving with a change asks. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { Button, Select, Skeleton, TabButtons, TextInput, toast } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count } from '../../data/format'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const props = defineProps({
  customerId: { type: String, required: true },
  customerName: { type: String, required: true },
  access: { type: Object, required: true },
})

const emit = defineEmits(['saved'])
const open = defineModel('open', { type: Boolean, required: true })

const options = useAdminRead('partner_api.get_partner_access_options', { quiet: true })
const isNew = props.access.status !== 'Active'
const give = useAdminAction('partner_api.give_partner_access', { quiet: true })
const change = useAdminAction('partner_api.save_partner_access_limits', { quiet: true })

// A customer with no access yet starts with what only reads; sending orders is ticked by the merchant.
const has = (key, fallback) => (props.access.status ? Boolean(props.access[key]) : fallback)
const initial = {
  shop: props.access.shop ?? '',
  scope_catalogue: has('scope_catalogue', true),
  scope_prices: has('scope_prices', true),
  scope_stock: has('scope_stock', true),
  stock_as_quantity: has('stock_as_quantity', true),
  scope_orders: has('scope_orders', false),
  scope_send_orders: has('scope_send_orders', false),
  auto_confirm_orders: has('auto_confirm_orders', false),
  calls_per_minute: props.access.calls_per_minute || 60,
  calls_per_day: props.access.calls_per_day || 5000,
  stock_warehouses: [...(props.access.stock_warehouses ?? [])],
}
const form = reactive({ ...initial, stock_warehouses: [...initial.stock_warehouses] })
const isDirty = computed(() => JSON.stringify(form) !== JSON.stringify(initial))
const isSaving = computed(() => give.loading || change.loading)

// The bounds of the server (commera_partner_access.py), said under the field before the call.
const LIMITS = [
  ['calls_per_minute', __('Calls per minute'), 600],
  ['calls_per_day', __('Calls per day'), 1000000],
]
const limitErrors = computed(() => {
  const errors = {}
  for (const [key, label, top] of LIMITS) {
    const value = form[key]
    if (!Number.isInteger(value) || value < 1 || value > top) errors[key] = __('{0}: a whole number between 1 and {1}.', [label, count(top)])
  }
  if (!Object.keys(errors).length && form.calls_per_day < form.calls_per_minute) errors.calls_per_day = __('At least as many as per minute.')
  return errors
})
const isValid = computed(() => !Object.keys(limitErrors.value).length)
const refusal = ref('')
watch(form, () => (refusal.value = ''))

const shopOptions = computed(() => (options.data?.shops ?? []).map((name) => ({ label: name, value: name })))
const shop = computed({
  get: () => form.shop || options.data?.default_shop || '',
  set: (value) => (form.shop = value),
})

const summary = computed(() =>
  [
    [__('Customer'), props.customerName],
    [__('Shop'), shop.value],
    [__('Rights'), __('{0} of {1}', [rightsCount.value, RIGHTS.length])],
    [__('Orders'), form.scope_send_orders && (form.auto_confirm_orders ? __('confirmed automatically') : __('at your click'))],
    [__('Limits'), __('{0} / min · {1} / day', [count(form.calls_per_minute || 0), count(form.calls_per_day || 0)])],
  ].filter(([, value]) => value),
)
// Who asked is told by e-mail; an access given unasked waits in their account.
const keyNote =
  props.access.status === 'Requested'
    ? __('They receive an e-mail, then make their key in their account. You never see the key.')
    : __('They make their key in their account. You never see it.')

const RIGHTS = [
  ['scope_catalogue', __('Read the catalogue')],
  ['scope_prices', __('See their prices')],
  ['scope_stock', __('Read the stock')],
  ['scope_orders', __('Read their orders')],
  ['scope_send_orders', __('Send orders')],
]
// Chosen before and no longer allowed: moved to another company, switched off, turned into transit or rejects.
const barred = computed(() => props.access.stock_warehouses_barred ?? [])
const rightsCount = computed(() => RIGHTS.filter(([key]) => form[key]).length)

function toggleWarehouse(name) {
  form.stock_warehouses = form.stock_warehouses.includes(name)
    ? form.stock_warehouses.filter((item) => item !== name)
    : [...form.stock_warehouses, name]
}

async function beforeClose() {
  if (!isDirty.value) return true
  return askConfirm({
    title: __('Discard changes?'),
    message: __('What you changed on this access is not saved.'),
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
}

async function cancel() {
  if (await beforeClose()) open.value = false
}

async function submit() {
  refusal.value = ''
  if (isSaving.value || !isValid.value) return
  const values = {
    ...form,
    customer: props.customerId,
    stock_warehouses: JSON.stringify(form.stock_warehouses),
    auto_confirm_orders: form.scope_send_orders && form.auto_confirm_orders ? 1 : 0,
  }
  for (const key of Object.keys(values)) if (typeof values[key] === 'boolean') values[key] = values[key] ? 1 : 0
  try {
    if (await (isNew ? give : change).submit(values)) {
      emit('saved')
      toast.success(isNew ? __('Access given') : __('Saved'))
      open.value = false
    }
  } catch (error) {
    // Said beside the button, where it stays until something is changed; what was typed stays too.
    refusal.value = errorMessage(error)
  }
}
</script>

<template>
  <NeoDrawer
    v-model:open="open"
    :eyebrow="__('API access · {0}', [customerName])"
    :title="isNew ? __('Give access to your catalogue') : __('Change access')"
    :before-close="beforeClose"
  >
    <form id="partner-access" novalidate @submit.prevent="submit">
      <!-- Its place is kept while the shops are read: what is under it does not move under the pointer. -->
      <template v-if="shopOptions.length || (!options.data && !options.error)">
        <p class="neo-eyebrow neo-section !mt-0">{{ __('Their shop') }}</p>
        <label class="neo-help mb-1 block">{{ __('Prices and products of') }}</label>
        <Select v-if="shopOptions.length" v-model="shop" class="w-full max-w-sm" :options="shopOptions" />
        <Skeleton v-else class="h-[38px] w-full max-w-sm rounded-[9px]" />
        <p class="neo-help mt-1">{{ __('The price never depends on the address that is called.') }}</p>
      </template>

      <p class="neo-eyebrow neo-section">{{ __('What their key may do') }}</p>
      <div class="neo-field-grid neo-field-grid--rights">
        <div v-for="[key, label] in RIGHTS" :key="key">
          <label class="neo-check">
            <input v-model="form[key]" type="checkbox" />
            <span class="min-w-0">{{ label }}</span>
          </label>
          <TabButtons
            v-if="key === 'scope_stock' && form.scope_stock"
            :model-value="Number(form.stock_as_quantity)"
            class="mb-1.5 ms-[27px]"
            :options="[
              { label: __('Quantities'), value: 1 },
              { label: __('Yes / no'), value: 0 },
            ]"
            @update:model-value="form.stock_as_quantity = Boolean($event)"
          />
          <p v-if="key === 'scope_send_orders'" class="neo-help m-0 ms-[27px]">{{ __('never by card') }}</p>
        </div>
      </div>

      <template v-if="form.scope_stock && options.data && (options.data.warehouses.length || barred.length)">
        <p class="neo-eyebrow neo-section">{{ __('Warehouses counted in the stock') }}</p>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="name in options.data.warehouses"
            :key="name"
            type="button"
            class="neo-tag neo-tag--pick"
            :class="{ 'neo-tag--signal': form.stock_warehouses.includes(name) }"
            :aria-pressed="form.stock_warehouses.includes(name)"
            @click="toggleWarehouse(name)"
          >
            {{ name }}
            <span v-if="form.stock_warehouses.includes(name)" class="lucide-check ms-1 size-3.5" aria-hidden="true" />
          </button>
        </div>
        <p v-if="barred.length" class="neo-note mt-2">
          <span class="lucide-triangle-alert mt-0.5 size-4 shrink-0 text-ink-amber-7" aria-hidden="true" />
          <span>
            <strong>{{ barred.join(', ') }}</strong>
            {{ initial.stock_warehouses.length
              ? __('No longer counted: this company may not sell from there any more.')
              : __('No longer counted: this company may not sell from there any more. The partner reads « sold out » until you choose another one.') }}
          </span>
        </p>
        <p v-else class="neo-help mt-1">{{ __('None chosen: the stock the shop promises its visitors.') }}</p>
      </template>

      <template v-if="form.scope_send_orders">
        <p class="neo-eyebrow neo-section">{{ __('An order sent by the key') }}</p>
        <TabButtons
          :model-value="Number(form.auto_confirm_orders)"
          :options="[
            { label: __('Waits for your click'), value: 0 },
            { label: __('Confirmed automatically'), value: 1 },
          ]"
          @update:model-value="form.auto_confirm_orders = Boolean($event)"
        />
        <p class="neo-help mt-1">{{ __('It arrives marked « API ». Stock and credit are checked.') }}</p>
      </template>

      <p class="neo-eyebrow neo-section">{{ __('Limits') }}</p>
      <div class="grid grid-cols-[repeat(2,minmax(0,200px))] gap-3">
        <label v-for="[key, label, top] in LIMITS" :key="key" class="neo-help block">
          {{ label }}
          <TextInput
            v-model.number="form[key]"
            class="mt-1 w-full"
            type="number"
            min="1"
            :max="top"
            :aria-invalid="Boolean(limitErrors[key])"
          />
          <span v-if="limitErrors[key]" class="neo-error" role="alert">{{ limitErrors[key] }}</span>
        </label>
      </div>
    </form>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ isNew ? __('What will be created') : __('What the key will do') }}</p>
      <p class="neo-rail__title !mb-2">{{ __('An API access') }}</p>
      <dl class="m-0">
        <div v-for="[label, value] in summary" :key="label" class="neo-row items-start justify-between">
          <dt>{{ label }}</dt>
          <dd class="m-0 min-w-0 break-words text-end">{{ value }}</dd>
        </div>
      </dl>
      <p v-if="!access.key_id" class="neo-note mt-3">
        <span class="lucide-key-round mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ keyNote }}</span>
      </p>
      <div class="mt-auto flex flex-col gap-2 pt-4">
        <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
        <p v-else-if="isNew && rightsCount && isValid" class="m-0 flex items-center gap-1 text-sm-semibold text-ink-green-7">
          <span class="lucide-check size-3.5" aria-hidden="true" />{{ __('Ready') }}
        </p>
        <Button
          variant="solid"
          theme="gray"
          size="md"
          type="submit"
          form="partner-access"
          :loading="isSaving"
          :disabled="!isValid || (!isNew && !isDirty)"
          :label="isNew ? __('Give access') : __('Save')"
        >
          <template #suffix><kbd class="neo-key">↵</kbd></template>
        </Button>
        <Button variant="outline" size="md" :label="__('Cancel')" @click="cancel">
          <template #suffix><kbd class="neo-key">Esc</kbd></template>
        </Button>
      </div>
    </template>
  </NeoDrawer>
</template>
