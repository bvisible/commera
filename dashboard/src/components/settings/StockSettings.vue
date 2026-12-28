<!-- //// Neoffice — added file (no upstream equivalent): selling from the store's stock and from a supplier's. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Alert, Badge, Button, SettingsBody, SettingsRow, Switch, toast } from 'frappe-ui'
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

// Where the shop counts its stock: a warehouse, or a group, whose orders each name one of its warehouses.
const SHOWN = 4
const shop = computed(() => (screen.value?.shop?.warehouse ? screen.value.shop : null))
const shopStock = computed(() => {
  if (!shop.value?.is_group) return __('The shop counts its stock there.')
  const names = shop.value.warehouses
  if (!names.length) return ''
  const shown = names.slice(0, SHOWN).join(', ') + (names.length > SHOWN ? '…' : '')
  return __('A group: the shop counts the stock of {0}. The goods leave from the one that holds them.', [shown])
})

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

      <div v-else class="divide-y divide-outline-gray-1">
        <div v-for="{ warehouse, label, problem } in screen.shop?.problems" :key="warehouse" class="py-3">
          <Alert
            theme="red"
            variant="subtle"
            :title="__('What is sold from {0} cannot be ordered', [label])"
            :description="problem"
          />
        </div>
        <SettingsRow v-if="shop" :title="__('Warehouse of the shop')" :description="shopStock">
          <span class="text-base text-ink-gray-8">{{ shop.label }}</span>
        </SettingsRow>

        <EmptyState
          v-if="!screen.available"
          compact
          icon="lucide-warehouse"
          :title="__('One stock only')"
          :description="__('Selling from several stocks needs the Webshop app.')"
        />

        <template v-else>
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
        </template>
      </div>
    </SettingsBody>
  </template>
</template>
