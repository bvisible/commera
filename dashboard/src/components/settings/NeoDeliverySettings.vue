<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Delivery, one list for every shop (design board 07e): each line says in which shops and for whom the option is
     offered. Price rows, carriers and the delivery test stay upstream's screen, one window away, so nothing is lost. -->
<script setup>
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { Button, Skeleton, Switch, toast } from 'frappe-ui'
import ShippingSections from './ShippingSections.vue'
import NeoBanner from '../neo/NeoBanner.vue'
import NeoChargeAccount from '../neo/NeoChargeAccount.vue'
import NeoDeliveryDrawer from '../neo/NeoDeliveryDrawer.vue'
import NeoDrawer from '../neo/NeoDrawer.vue'
import { useDeliveryOptions } from '../../data/deliveryOptions'
import { fullMoney } from '../../data/format'
import { settingsHeadAction } from '../../data/settingsHead'
import { __ } from '../../data/translation'

const props = defineProps({ active: { type: Boolean, default: false } })

const store = useDeliveryOptions()
watch(() => props.active, (isActive) => isActive && store.loadOnce(), { immediate: true })

const options = computed(() => store.options.value)
const figures = computed(() => [{ value: options.value.length, label: __('Deliveries') }])

const editingName = ref('')
const isOpen = ref(false)
const isRatesOpen = ref(false)
const editing = computed(() => options.value.find((option) => option.name === editingName.value) ?? null)

function open(name = '') {
  editingName.value = name
  isOpen.value = true
}

async function toggle(option, enabled) {
  const saved = await store.mutate('toggle_delivery_option', { name: option.name, enabled: enabled ? 1 : 0 })
  if (saved) toast.success(enabled ? __('{0} is on', [option.title]) : __('{0} is off', [option.title]))
}

const priceLabel = (amount, currency) => (Number(amount) ? fullMoney(amount, currency) : __('Free', null, 'Price'))
function meta(option) {
  if (option.fixed_price) return priceLabel(option.fixed_price.amount, option.fixed_price.currency)
  const rows = store.ruleRows.value.filter((row) => row.shipping_service === option.name)
  // One row from nothing to no limit is one price for every cart.
  if (rows.length === 1 && !Number(rows[0].from_value) && !Number(rows[0].to_value)) {
    return priceLabel(rows[0].free_shipping ? 0 : rows[0].shipping_amount)
  }
  if (rows.length) return rows.length === 1 ? __('1 price row') : __('{0} price rows', [rows.length])
  if (option.custom_shipping_rule) return __('Priced by the shipping rule {0}', [option.custom_shipping_rule])
  if (option.is_live) return __('Price from the carrier')
  return __('No price row: not offered at checkout')
}

// The shop's head carries the create button while this part is shown.
const action = { label: __('Add a service'), run: () => open() }
function claim() {
  settingsHeadAction.value = store.readOnly.value ? null : action
}
function release() {
  if (settingsHeadAction.value === action) settingsHeadAction.value = null
}
watch(() => store.readOnly.value, claim)
onMounted(claim)
onActivated(claim)
onDeactivated(release)
onUnmounted(release)

// The desk opens on the rule to complete, or on the field where one is chosen.
function openFeeVatRule() {
  const rule = store.feeVatGap.value?.rule
  window.location.href = rule ? `/app/shipping-rule/${encodeURIComponent(rule)}` : '/app/commera-settings#shipping_rule'
}

const feeVatMessage = computed(() =>
  store.feeVatGap.value?.rule
    ? __("Buyers are not offered your paid delivery prices: the store's Shipping Rule has no VAT template.")
    : __('Buyers are not offered your paid delivery prices: the store has no Shipping Rule with a VAT template.'),
)
</script>

<template>
  <div class="flex flex-col gap-4">
    <NeoBanner
      :title="__('Delivery')"
      :sentence="__('One list for all the shops. On each line: in which shops, and for whom.')"
      :figures="figures"
    />

    <p v-if="store.loadError.value" class="neo-note">
      {{ __('These could not be loaded.') }}
      <Button :label="__('Try again')" variant="ghost" @click="store.load()" />
    </p>
    <div v-else-if="!store.loaded.value" class="neo-lines" aria-hidden="true">
      <Skeleton v-for="row in 3" :key="row" class="h-16 w-full rounded-lg" />
    </div>

    <template v-else>
      <div v-if="store.feeVatGap.value" class="neo-note flex-wrap items-center justify-between">
        <span class="min-w-0 flex-1">{{ feeVatMessage }}</span>
        <Button variant="outline" :label="store.feeVatGap.value.rule ? __('Open the rule') : __('Choose the rule')" @click="openFeeVatRule" />
      </div>
      <div class="neo-lines" role="list">
        <div class="neo-lines__head neo-grid neo-eyebrow">
          <span>{{ __('Delivery') }}</span>
          <span>{{ __('Shops') }}</span>
          <span>{{ __('Customer groups') }}</span>
          <span>{{ __('Offered') }}</span>
        </div>
        <div v-for="option in options" :key="option.name" class="neo-line neo-grid" role="listitem">
          <div class="flex min-w-0 items-center gap-3">
            <span class="neo-line__mark" aria-hidden="true"><span class="lucide-package size-5" /></span>
            <div class="min-w-0">
              <p class="neo-line__name m-0">{{ option.title }}</p>
              <p class="neo-line__meta m-0">{{ meta(option) }}</p>
            </div>
          </div>
          <div class="neo-cell--where flex min-w-0 flex-wrap items-center gap-1.5" :data-label="__('Shops')">
            <span v-if="!option.shops.length" class="neo-line__quiet">{{ __('All shops') }}</span>
            <span v-for="shop in option.shops" :key="shop" class="neo-tag">{{ shop }}</span>
          </div>
          <div class="neo-cell--where flex min-w-0 flex-wrap items-center gap-1.5" :data-label="__('Customer groups')">
            <span v-if="!option.customer_groups.length" class="neo-line__quiet">{{ __('Everyone') }}</span>
            <span v-for="group in option.customer_groups" :key="group" class="neo-tag">{{ group }}</span>
          </div>
          <div class="flex items-center justify-between gap-3">
            <Switch
              v-if="!store.readOnly.value"
              class="neo-switch"
              size="sm"
              :aria-label="__('Offer {0} at checkout', [option.title])"
              :model-value="Boolean(option.enabled)"
              :disabled="store.loading.value"
              @update:model-value="toggle(option, $event)"
            />
            <span v-else class="neo-pill" :class="option.enabled ? 'neo-pill--success' : 'neo-pill--muted'">
              {{ option.enabled ? __('Offered') : __('Not offered') }}
            </span>
            <Button
              variant="ghost"
              icon="lucide-chevron-right"
              class="rtl:rotate-180"
              :aria-label="__('Configure {0}', [option.title])"
              @click="open(option.name)"
            />
          </div>
        </div>
      </div>

      <p class="neo-note">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __('Nothing ticked:') }} <strong>{{ __('everywhere, for everyone') }}</strong>.</span>
      </p>

      <p>
        <Button variant="outline" theme="gray" :label="__('Prices by amount, carriers and test')" @click="isRatesOpen = true" />
      </p>

      <NeoChargeAccount :active="active" />
    </template>

    <NeoDeliveryDrawer v-model:open="isOpen" :option="editing" :store="store" @created="open" />

    <NeoDrawer v-model:open="isRatesOpen" :eyebrow="__('Delivery')" :title="__('Prices, carriers and test')">
      <div class="neo-settings-page">
        <ShippingSections :active="isRatesOpen" />
      </div>
    </NeoDrawer>
  </div>
</template>
