<!-- //// Neoffice — added file (no upstream equivalent).
     Give or change a customer's API access (design board 09). Nothing is written before the button; leaving with a change asks. -->
<script setup>
import { computed, reactive } from 'vue'
import { Button, Select, TabButtons, TextInput, toast } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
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
const give = useAdminAction('partner_api.give_partner_access')
const change = useAdminAction('partner_api.save_partner_access_limits')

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

const shopOptions = computed(() => (options.data?.shops ?? []).map((name) => ({ label: name, value: name })))
const shop = computed({
  get: () => form.shop || options.data?.default_shop || '',
  set: (value) => (form.shop = value),
})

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
  if (isSaving.value) return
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
  } catch {
    // useAdminAction has already said why; what was typed stays.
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
    <form id="partner-access" @submit.prevent="submit">
      <template v-if="shopOptions.length">
        <p class="neo-eyebrow neo-section">{{ __('Their shop') }}</p>
        <label class="neo-help mb-1 block">{{ __('Prices and products of') }}</label>
        <Select v-model="shop" class="w-full max-w-sm" :options="shopOptions" />
        <p class="neo-help mt-1">{{ __('The price never depends on the address that is called.') }}</p>
      </template>

      <p class="neo-eyebrow neo-section">{{ __('What their key may do') }}</p>
      <div class="neo-field-grid">
        <div v-for="[key, label] in RIGHTS" :key="key">
          <label class="neo-check">
            <input v-model="form[key]" type="checkbox" />
            <span class="min-w-0">{{ label }}</span>
          </label>
          <TabButtons
            v-if="key === 'scope_stock' && form.scope_stock"
            :model-value="Number(form.stock_as_quantity)"
            class="mt-1"
            :options="[
              { label: __('Quantities'), value: 1 },
              { label: __('Yes / no'), value: 0 },
            ]"
            @update:model-value="form.stock_as_quantity = Boolean($event)"
          />
          <p v-if="key === 'scope_send_orders'" class="neo-help mt-1">{{ __('never by card') }}</p>
        </div>
      </div>

      <template v-if="form.scope_stock && options.data && (options.data.warehouses.length || barred.length)">
        <p class="neo-eyebrow neo-section">{{ __('Warehouses counted in the stock') }}</p>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="name in options.data.warehouses"
            :key="name"
            type="button"
            class="neo-chip"
            :aria-pressed="form.stock_warehouses.includes(name)"
            :aria-current="form.stock_warehouses.includes(name) ? 'true' : undefined"
            @click="toggleWarehouse(name)"
          >
            {{ name }}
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
      <div class="flex flex-wrap gap-3">
        <label class="neo-help block">
          {{ __('Calls per minute') }}
          <TextInput v-model.number="form.calls_per_minute" class="mt-1 w-44" type="number" min="1" />
        </label>
        <label class="neo-help block">
          {{ __('Calls per day') }}
          <TextInput v-model.number="form.calls_per_day" class="mt-1 w-44" type="number" min="1" />
        </label>
      </div>
    </form>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ isNew ? __('What will be created') : __('What the key will do') }}</p>
      <dl class="m-0 divide-y divide-outline-gray-1 text-sm">
        <div class="flex justify-between gap-3 py-2">
          <dt class="text-ink-gray-6">{{ __('Customer') }}</dt>
          <dd class="m-0 min-w-0 truncate text-ink-gray-9" :title="customerName">{{ customerName }}</dd>
        </div>
        <div v-if="shop" class="flex justify-between gap-3 py-2">
          <dt class="text-ink-gray-6">{{ __('Shop') }}</dt>
          <dd class="m-0 min-w-0 truncate text-ink-gray-9" :title="shop">{{ shop }}</dd>
        </div>
        <div class="flex justify-between gap-3 py-2">
          <dt class="text-ink-gray-6">{{ __('Rights') }}</dt>
          <dd class="m-0 text-ink-gray-9">{{ __('{0} of {1}', [rightsCount, RIGHTS.length]) }}</dd>
        </div>
        <div v-if="form.scope_send_orders" class="flex justify-between gap-3 py-2">
          <dt class="text-ink-gray-6">{{ __('Orders') }}</dt>
          <dd class="m-0 text-ink-gray-9">{{ form.auto_confirm_orders ? __('confirmed automatically') : __('at your click') }}</dd>
        </div>
        <div class="flex justify-between gap-3 py-2">
          <dt class="text-ink-gray-6">{{ __('Limits') }}</dt>
          <dd class="m-0 tabular-nums text-ink-gray-9">
            {{ __('{0} / min · {1} / day', [count(form.calls_per_minute || 0), count(form.calls_per_day || 0)]) }}
          </dd>
        </div>
      </dl>
      <p v-if="!access.key_id" class="neo-note mt-3">
        {{ __('They make their key in their account. You never see it.') }}
      </p>
      <div class="mt-auto flex flex-col gap-2 pt-4">
        <Button
          variant="solid"
          theme="gray"
          size="md"
          type="submit"
          form="partner-access"
          :loading="isSaving"
          :disabled="!isNew && !isDirty"
          :label="isNew ? __('Give access') : __('Save')"
        />
        <Button variant="outline" size="md" :label="__('Cancel')" @click="cancel" />
      </div>
    </template>
  </NeoDrawer>
</template>
