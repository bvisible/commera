<script setup>
import { computed, reactive, ref, useId } from 'vue'
import { Button, Combobox, FormControl, SettingsBody, dialog, toast } from 'frappe-ui'
import { beforeTaxLabel, typedAmount } from '../../data/deliverySums' //// Neoffice
import { symbolFor } from '../../data/format'
import { __ } from '../../data/translation'
import SettingsConfigHeader from './SettingsConfigHeader.vue'

const props = defineProps({
  row: { type: Object, default: null },
  draft: { type: Object, default: null },
  options: { type: Array, default: () => [] },
  offlineProvider: { type: String, default: '' },
  currency: { type: String, default: '' },
  pricesIncludeTax: { type: Boolean, default: false }, //// Neoffice
  submit: { type: Function, required: true },
  remove: { type: Function, required: true },
})

const emit = defineEmits(['back', 'new-service'])

const formId = useId()
const isEdit = computed(() => Boolean(props.row))
const moneyUnit = symbolFor(props.currency || undefined)
const saving = ref(false)

const source = props.draft ?? props.row ?? {}
const values = reactive({
  shipping_service: source.shipping_service ?? null,
  //// Neoffice — the total as a buyer reads it; the server writes what the rule keeps, before tax.
  shown_from: String(Number(source.shown_from) || 0),
  shipping_amount: source.free_shipping ? '0' : String(Number(source.shipping_amount) || 0),
})

//// Neoffice — says whether the total holds the tax
const totalLabel = computed(() =>
  props.pricesIncludeTax ? __('Order total from, tax included') : __('Order total from'),
)

//// Neoffice — the sum the rule holds now; nothing while another one is being typed.
const totalHint = computed(() => {
  const unchanged = isEdit.value && typedAmount(values.shown_from) === Number(props.row.shown_from)
  const kept = unchanged ? beforeTaxLabel(props.row.from_value, props.pricesIncludeTax) : ''
  return [__('Includes this amount.'), kept && __('In the rule: {0}.', [kept])].filter(Boolean).join(' ')
})

const serviceOptions = computed(() => {
  const groups = new Map()
  for (const option of props.options) {
    const group = option.provider || props.offlineProvider
    if (!groups.has(group)) groups.set(group, [])
    groups.get(group).push({ label: option.title, value: option.name })
  }
  const ordered = [...groups.entries()].sort(([first], [second]) =>
    first === props.offlineProvider ? -1 : second === props.offlineProvider ? 1 : first.localeCompare(second),
  )
  return [
    //// Neoffice — "Offline" is the name the server keeps, not a word for the merchant.
    ...ordered.map(([group, options]) => ({
      group: group === props.offlineProvider ? __('Offline') : group,
      options,
    })),
    {
      group: __('More'),
      hideLabel: true,
      options: [
        {
          label: __('New service…'),
          icon: 'lucide-plus',
          onClick: () => emit('new-service', { ...values }),
        },
      ],
    },
  ]
})

async function save() {
  if (!values.shipping_service) {
    toast.error(__('Pick the service this row prices.'))
    return
  }
  //// Neoffice — upstream saved « 99,90 » as 0; the total is typed as a buyer reads it.
  const sums = { shown_from: typedAmount(values.shown_from), shipping_amount: typedAmount(values.shipping_amount) }
  const unread = Object.keys(sums).find((field) => Number.isNaN(sums[field]))
  if (unread) {
    const label = unread === 'shown_from' ? totalLabel.value : __('Charge')
    toast.error(__('{0} "{1}" is not a number.', [label, values[unread]]))
    return
  }
  saving.value = true
  try {
    //// Neoffice — the two sums read above
    const saved = await props.submit({ shipping_service: values.shipping_service, ...sums })
    if (!saved) return

    toast.success(isEdit.value ? __('Rule row saved') : __('Rule row added'))
    emit('back')
  } finally {
    saving.value = false
  }
}

function confirmDelete() {
  dialog.confirm({
    title: __('Delete this rule row?'),
    message: __(
      'If a lower price step exists for this service, it will cover these orders instead. Otherwise, shoppers will no longer see this service for these order totals.',
    ),
    theme: 'red',
    confirmLabel: __('Delete row'),
    onConfirm: async () => {
      const saved = await props.remove()
      if (!saved) return
      toast.success(__('Rule row deleted'))
      emit('back')
    },
  })
}
</script>

<template>
  <SettingsConfigHeader
    :title="isEdit ? __('Edit rule row') : __('Add a rule row')"
    :description="__('From this order total up to the next row of the same service, checkout charges this.')"
    @back="emit('back')"
  >
    <template #actions>
      <Button
        type="submit"
        :form="formId"
        variant="solid"
        theme="gray"
        :loading="saving"
        :label="isEdit ? __('Save row') : __('Add row')"
      />
    </template>
  </SettingsConfigHeader>

  <SettingsBody v-scroll-fade>
    <form :id="formId" class="divide-y divide-outline-gray-1" @submit.prevent="save">
      <div class="py-3.5">
        <Combobox
          v-model="values.shipping_service"
          class="w-full"
          trigger="button"
          :label="__('Service')"
          required
          :options="serviceOptions"
          :placeholder="__('Pick a service')"
        />
      </div>

      <div class="grid grid-cols-1 gap-x-3 gap-y-4 py-3.5 sm:grid-cols-2">
        <!-- //// Neoffice — the total as a buyer reads it, and what the rule keeps of it -->
        <FormControl
          v-model="values.shown_from"
          type="text"
          inputmode="decimal"
          :label="totalLabel"
          :description="totalHint"
        >
          <template #prefix><span class="text-sm text-ink-gray-5">{{ moneyUnit }}</span></template>
        </FormControl>
        <FormControl
          v-model="values.shipping_amount"
          type="text"
          inputmode="decimal"
          :label="__('Charge')"
          :description="__('0 makes it free.')"
        >
          <template #prefix><span class="text-sm text-ink-gray-5">{{ moneyUnit }}</span></template>
        </FormControl>
      </div>

      <div v-if="isEdit" class="py-3.5">
        <Button
          :label="__('Delete row')"
          icon-left="lucide-trash-2"
          variant="subtle"
          theme="red"
          @click="confirmDelete"
        />
      </div>
    </form>
  </SettingsBody>
</template>
