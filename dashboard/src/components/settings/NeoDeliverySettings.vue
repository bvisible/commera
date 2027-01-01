<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Delivery, one list for every shop (design board 07e): each line says in which shops and for whom the option is
     offered. Price rows, carriers and the delivery test stay upstream's screen, one window away, so nothing is lost. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Skeleton, Switch, toast } from 'frappe-ui'
import ShippingSections from './ShippingSections.vue'
import SwissPostHelp from './SwissPostHelp.vue'
import NeoChargeAccount from '../neo/NeoChargeAccount.vue'
import NeoDeliveryDrawer from '../neo/NeoDeliveryDrawer.vue'
import NeoDrawer from '../neo/NeoDrawer.vue'
import NeoSettingsPane from '../neo/NeoSettingsPane.vue'
import { useDeliveryOptions } from '../../data/deliveryOptions'
import { freeFromLabel } from '../../data/deliverySums'
import { fullMoney } from '../../data/format'
import { __ } from '../../data/translation'

const props = defineProps({ active: { type: Boolean, default: false } })

const store = useDeliveryOptions()
watch(() => props.active, (isActive) => isActive && store.loadOnce(), { immediate: true })

const options = computed(() => store.options.value)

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
  if (option.custom_shipping_rule) {
    const rule = __('Priced by the shipping rule {0}', [option.custom_shipping_rule])
    return option.free_from ? `${rule} · ${freeFromLabel(option.free_from)}` : rule
  }
  if (option.is_live) return __('Price from the carrier')
  return __('No price row: not offered at checkout')
}

// In which shops, and for whom: nothing ticked is everywhere, for everyone.
function where({ shops, customer_groups: groups }) {
  const whom = groups.length ? `${__('For:')} ${groups.join(', ')}` : __('Everyone')
  return [shops.join(', ') || __('All shops'), whom].join(' · ')
}

function placeWarning(option) {
  if (option.awaits_place) return __('The buyers collect the orders of this option: choose the place where they come.')
  return option.collected_at && !option.takes_pickups
    ? __('This place takes no pickups any more: the buyers cannot choose it.')
    : ''
}

// The desk opens on the rule to complete, or on the field where one is chosen.
function openFeeVatRule(rule) {
  window.location.href = rule ? `/app/shipping-rule/${encodeURIComponent(rule)}` : '/app/commera-settings#shipping_rule'
}

const feeVatMessage = computed(() =>
  store.feeVatGap.value?.rule
    ? __("Buyers are not offered your paid delivery prices: the store's Shipping Rule has no VAT template.")
    : __('Buyers are not offered your paid delivery prices: the store has no Shipping Rule with a VAT template.'),
)

// The two fields as the desk names them: ERPNext's words, not ours to translate.
const RULE_FIELDS = ['Taxable account', 'Tax is included in the price']
const fillRuleMessage = __(
  'This price enters your accounts without VAT. In its Shipping Rule, choose a template under « {0} » and tick « {1} », so buyers pay the same.',
  RULE_FIELDS.map((label) => __(label)),
)
const askForRuleMessage = __(
  'This price enters your accounts without VAT: its Shipping Rule has no VAT template. The person who keeps your accounts can add one.',
)
</script>

<template>
  <NeoSettingsPane
    :title="__('Delivery')"
    :sentence="__('One list for all the shops. On each line: in which shops, and for whom.')"
  >
    <template v-if="!store.readOnly.value" #actions>
      <Button variant="solid" theme="gray" icon-left="lucide-plus" :label="__('Add a service')" @click="open()" />
    </template>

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
        <Button variant="outline" :label="store.feeVatGap.value.rule ? __('Open the rule') : __('Choose the rule')" @click="openFeeVatRule(store.feeVatGap.value.rule)" />
      </div>
      <div class="neo-set" role="list">
        <div v-for="option in options" :key="option.name" class="neo-set__row" role="listitem">
          <span class="neo-line__mark" aria-hidden="true"><span :class="option.collected_at ? 'lucide-store' : 'lucide-package'" class="size-5" /></span>
          <div class="neo-set__text">
            <p class="neo-line__name m-0">{{ option.title }}</p>
            <p class="neo-line__meta m-0">{{ option.collected_at ? __('Collected in store: {0}', [option.collected_at]) : meta(option) }}</p>
            <p v-if="!option.collected_at" class="neo-set__where">{{ where(option) }}</p>
            <p v-if="placeWarning(option)" class="neo-note neo-note--warn mt-2 w-full" data-place-warning>{{ placeWarning(option) }}</p>
            <div v-if="option.without_vat" class="neo-note neo-note--warn neo-note--act mt-2 w-full" data-without-vat>
              <p>{{ option.may_change_rule ? fillRuleMessage : askForRuleMessage }}</p>
              <Button
                v-if="option.may_change_rule"
                variant="outline"
                size="sm"
                :label="__('Open the rule')"
                :aria-label="`${__('Open the rule')} ${option.custom_shipping_rule}`"
                @click="openFeeVatRule(option.custom_shipping_rule)"
              />
            </div>
          </div>
          <div class="neo-set__acts">
            <Button
              variant="outline"
              theme="gray"
              size="sm"
              :label="__('Configure')"
              :aria-label="__('Configure {0}', [option.title])"
              @click="open(option.name)"
            />
            <span v-if="option.collected_at" class="neo-pill neo-pill--muted">{{ __('Store pickup') }}</span>
            <Switch
              v-else-if="!store.readOnly.value"
              size="sm"
              :aria-label="__('Offer {0} at checkout', [option.title])"
              :model-value="Boolean(option.enabled)"
              :disabled="store.loading.value"
              @update:model-value="toggle(option, $event)"
            />
            <!-- //// Neoffice — the context: alone, « Offered » takes the gender of another app's word. -->
            <span v-else class="neo-pill" :class="option.enabled ? 'neo-pill--success' : 'neo-pill--muted'">
              {{ option.enabled ? __('Offered', null, 'Delivery method') : __('Not offered', null, 'Delivery method') }}
            </span>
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
  </NeoSettingsPane>

  <NeoDeliveryDrawer v-model:open="isOpen" :option="editing" :store="store" @created="open" />

  <NeoDrawer v-model:open="isRatesOpen" :eyebrow="__('Delivery')" :title="__('Prices, carriers and test')">
    <div class="neo-settings-page">
      <ShippingSections :active="isRatesOpen" />
    </div>
    <template #rail>
      <SwissPostHelp />
    </template>
  </NeoDrawer>
</template>
