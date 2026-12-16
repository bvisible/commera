<!-- //// Neoffice — added file (no upstream equivalent): selling from the store's stock and from a supplier's. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Badge, Button, SettingsBody, SettingsRow, Switch, toast } from 'frappe-ui'
import SettingsPanelHeader from './SettingsPanelHeader.vue'
import EmptyState from '../EmptyState.vue'
import SettingsSkeleton from './SettingsSkeleton.vue'
import StockSourceConfig from './StockSourceConfig.vue'
import { stockSources } from '../../data/stockSources'
import { onSettingsClose } from '../../ia/settings'
import { __ } from '../../data/translation'

const props = defineProps({
  active: { type: Boolean, default: false },
})

const { screen, loadError, loading: saving, enabled, sources, mutate } = stockSources

// The open stock, by warehouse: the row is replaced by every answer of the server. `''` is a new one.
const editing = ref(null)
const current = computed(() => sources.value.find((source) => source.warehouse === editing.value) ?? null)

watch(() => props.active, (isActive) => isActive && stockSources.load(), { immediate: true })
onSettingsClose(() => (editing.value = null))

function setSwitch(fieldname, value, message) {
  return mutate('save_stock_switches', { [fieldname]: value ? 1 : 0 }).then((saved) => saved && toast.success(message))
}

async function saveSource(values) {
  if (!(await mutate('save_stock_source', values))) return
  editing.value = null
  toast.success(__('Stock saved'))
}

async function removeSource() {
  if (!(await mutate('delete_stock_source', { warehouse: editing.value }))) return
  editing.value = null
  toast.success(__('Stock removed'))
}
</script>

<template>
  <StockSourceConfig
    v-if="editing !== null"
    :key="editing"
    :source="current"
    :visibility-options="screen?.visibility_options"
    :saving="saving"
    @back="editing = null"
    @save="saveSource"
    @remove="removeSource"
  />

  <template v-else>
    <SettingsPanelHeader
      :title="__('Stock and sources')"
      :description="__('Sell from your store and from your supplier\'s stock.')"
    />

    <SettingsBody v-scroll-fade>
      <EmptyState
        v-if="loadError && !screen"
        compact
        icon="lucide-triangle-alert"
        :title="__('This could not be loaded')"
        :description="__('The stocks may still be set. This panel just cannot say.')"
      >
        <Button :label="__('Try again')" variant="subtle" theme="gray" @click="stockSources.load()" />
      </EmptyState>

      <SettingsSkeleton v-else-if="!screen" :rows="3" />

      <EmptyState
        v-else-if="!screen.available"
        compact
        icon="lucide-warehouse"
        :title="__('One stock only')"
        :description="__('Selling from several stocks needs the Webshop app.')"
      />

      <div v-else class="divide-y divide-outline-gray-1">
        <SettingsRow
          :title="__('Sell from several stocks')"
          :description="
            sources.length
              ? __('Shoppers choose where their order comes from, with its delay.')
              : __('Add a stock first.')
          "
        >
          <Switch
            size="sm"
            :model-value="enabled"
            :disabled="saving || !sources.length"
            @update:model-value="setSwitch('enable_multi_warehouse', $event, __('Saved'))"
          />
        </SettingsRow>

        <SettingsRow
          v-for="source in sources"
          :key="source.warehouse"
          :title="source.display_label || source.warehouse"
          :description="source.warehouse"
        >
          <div class="flex items-center gap-2">
            <Badge v-if="source.is_supplier_source" theme="blue" variant="subtle">{{ __('Supplier') }}</Badge>
            <Button :label="__('Edit')" variant="subtle" theme="gray" @click="editing = source.warehouse" />
          </div>
        </SettingsRow>

        <div class="py-3">
          <Button :label="__('Add a stock')" icon-left="lucide-plus" variant="subtle" theme="gray" @click="editing = ''" />
        </div>

        <template v-if="enabled">
          <SettingsRow
            :title="__('Prepare supplier orders')"
            :description="__('A draft purchase order for every order that takes goods from a supplier. Nothing is sent.')"
          >
            <Switch
              size="sm"
              :model-value="Boolean(screen.enable_supplier_procurement)"
              :disabled="saving"
              @update:model-value="setSwitch('enable_supplier_procurement', $event, __('Saved'))"
            />
          </SettingsRow>
          <SettingsRow
            :title="__('Reserve received goods')"
            :description="__('Goods received from the supplier are kept for the customer\'s order.')"
          >
            <Switch
              size="sm"
              :model-value="Boolean(screen.reserve_stock_on_receipt)"
              :disabled="saving"
              @update:model-value="setSwitch('reserve_stock_on_receipt', $event, __('Saved'))"
            />
          </SettingsRow>
        </template>
      </div>
    </SettingsBody>
  </template>
</template>
