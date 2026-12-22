<!-- //// Neoffice — added file (no upstream equivalent).
     The account delivery charges post to. Upstream keeps it in its cash on delivery panel, which the shop does not show. -->
<script setup>
import { SettingsRow } from 'frappe-ui'
import SettingsLinkControl from '../settings/SettingsLinkControl.vue'
import { useSettingsTab } from '../../data/useSettingsTab'
import { __ } from '../../data/translation'

const props = defineProps({ active: { type: Boolean, default: false } })

const ACCOUNT_FIELD = { fieldname: 'charge_account_head', options: 'Account' }

const { settings, values, commit } = useSettingsTab('payments', () => props.active)
</script>

<template>
  <SettingsRow v-if="!settings.error" :title="__('Charge account')" :description="__('Delivery charges post here too.')">
    <SettingsLinkControl
      :field="ACCOUNT_FIELD"
      :model-value="values.charge_account_head ?? ''"
      options-path="settings.get_link_options"
      class="w-full sm:w-72"
      @update:model-value="commit('charge_account_head', $event, __('Charge account'))"
    />
  </SettingsRow>
</template>
