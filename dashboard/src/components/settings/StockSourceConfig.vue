<!-- //// Neoffice — added file (no upstream equivalent): one stock the shop sells from. -->
<script setup>
import { computed, reactive, useId } from 'vue'
import { Button, FormControl, SettingsBody, SettingsRow, Switch } from 'frappe-ui'
import SettingsConfigHeader from './SettingsConfigHeader.vue'
import SettingsLinkControl from './SettingsLinkControl.vue'
import { __ } from '../../data/translation'

const props = defineProps({
  // Null adds a stock: its warehouse is then chosen here.
  source: { type: Object, default: null },
  visibilityOptions: { type: Array, default: () => [] },
  saving: { type: Boolean, default: false },
})

const emit = defineEmits(['back', 'save', 'remove'])

const OPTIONS_PATH = 'stock_sources.get_stock_link_options'
const WAREHOUSE_FIELD = { fieldname: 'warehouse', options: 'Warehouse' }
const SUPPLIER_FIELD = { fieldname: 'supplier', options: 'Supplier' }

const formId = useId()
const values = reactive({
  warehouse: props.source?.warehouse ?? '',
  display_label: props.source?.display_label ?? '',
  is_supplier_source: Boolean(props.source?.is_supplier_source),
  supplier: props.source?.supplier ?? '',
  lead_time_days: props.source?.lead_time_days ?? 0,
  auto_enable_if_stock: props.source ? Boolean(props.source.auto_enable_if_stock) : true,
  visibility: props.source?.visibility || 'All sites',
})

const visibilityChoices = computed(() => props.visibilityOptions.map((value) => ({ label: __(value), value })))

function save() {
  emit('save', {
    ...values,
    is_supplier_source: values.is_supplier_source ? 1 : 0,
    auto_enable_if_stock: values.auto_enable_if_stock ? 1 : 0,
    supplier: values.is_supplier_source ? values.supplier : '',
  })
}
</script>

<template>
  <SettingsConfigHeader
    :title="source ? source.display_label || source.warehouse : __('Add a stock')"
    :description="source ? source.warehouse : __('A warehouse the shop can sell from.')"
    @back="emit('back')"
  >
    <template #actions>
      <Button v-if="source" :label="__('Remove')" variant="subtle" theme="red" :disabled="saving" @click="emit('remove')" />
      <Button
        :label="__('Save')"
        type="submit"
        :form="formId"
        variant="solid"
        theme="gray"
        :loading="saving"
        :disabled="!values.warehouse"
      />
    </template>
  </SettingsConfigHeader>

  <SettingsBody v-scroll-fade>
    <form :id="formId" class="flex flex-col gap-4 pt-4" @submit.prevent="save">
      <SettingsLinkControl
        v-if="!source"
        v-model="values.warehouse"
        :field="WAREHOUSE_FIELD"
        :options-path="OPTIONS_PATH"
        :label="__('Warehouse')"
        required
        class="!w-full"
      />
      <FormControl
        v-model="values.display_label"
        maxlength="140"
        :label="__('Name shoppers read')"
        :description="__('For example: Our store, or Supplier stock.')"
      />
      <FormControl
        v-model="values.lead_time_days"
        type="number"
        min="0"
        :label="__('Delivery delay (business days)')"
        :description="__('Shown to shoppers. 0 says nothing.')"
      />

      <div class="divide-y divide-outline-gray-1">
        <SettingsRow
          :title="__('A supplier\'s stock')"
          :description="__('Goods the store orders from a supplier once a customer has ordered them.')"
        >
          <Switch size="sm" v-model="values.is_supplier_source" />
        </SettingsRow>
        <SettingsRow
          :title="__('Offer it when it has stock')"
          :description="__('Every product with a quantity there offers this stock, with nothing to set on the product.')"
        >
          <Switch size="sm" v-model="values.auto_enable_if_stock" />
        </SettingsRow>
      </div>

      <SettingsLinkControl
        v-if="values.is_supplier_source"
        v-model="values.supplier"
        :field="SUPPLIER_FIELD"
        :options-path="OPTIONS_PATH"
        :label="__('Supplier')"
        class="!w-full"
      />
      <FormControl v-model="values.visibility" type="select" :label="__('Shown on')" :options="visibilityChoices" />
    </form>
  </SettingsBody>
</template>
