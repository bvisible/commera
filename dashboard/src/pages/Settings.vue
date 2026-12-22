<!-- //// Neoffice — added file (no upstream equivalent).
     Settings as a tab of the shop, not a window over it (design board 07c, readme §6.19): the parts are chips under the
     shop's tabs, and the chosen part draws in the page. Every panel of the old AppSettingsDialog is here, unchanged, so
     nothing it held is lost; the old /settings/<tab> links land on the same part. -->
<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { Button, Dropdown } from 'frappe-ui'
import AppPageHeader from '../components/AppPageHeader.vue'
import AdvancedSettings from '../components/settings/AdvancedSettings.vue'
import AiAgentsSettings from '../components/settings/AiAgentsSettings.vue'
import AppsSettings from '../components/settings/AppsSettings.vue'
import CheckoutSettings from '../components/settings/CheckoutSettings.vue'
import CloudSettingsPanel from '../components/settings/CloudSettingsPanel.vue'
import CustomerEmailsSettings from '../components/settings/CustomerEmailsSettings.vue'
import GeneralSettings from '../components/settings/GeneralSettings.vue'
import LanguagesSettings from '../components/settings/LanguagesSettings.vue'
import LocationsSettings from '../components/settings/LocationsSettings.vue'
import MarketsSettings from '../components/settings/markets/MarketsSettings.vue'
import NeoDeliverySettings from '../components/settings/NeoDeliverySettings.vue'
import NeoPaymentsSettings from '../components/settings/NeoPaymentsSettings.vue'
import NeoShopsSettings from '../components/settings/NeoShopsSettings.vue'
import NeoWholesaleSettings from '../components/settings/NeoWholesaleSettings.vue'
import PluginSettingsPanel from '../components/settings/PluginSettingsPanel.vue'
import PluginsSettings from '../components/settings/PluginsSettings.vue'
import StockSettings from '../components/settings/StockSettings.vue'
import TaxSettings from '../components/settings/TaxSettings.vue'
import WebhooksSettings from '../components/settings/webhooks/WebhooksSettings.vue'
import { refreshBilling } from '../data/cloudBilling'
import { refreshDomains } from '../data/cloudDomains'
import { paymentIntegrations } from '../data/integrations'
import { settingsHeadAction } from '../data/settingsHead'
import { loadShopsOnce, shopsPage } from '../data/shops'
import { webhookStore } from '../data/webhooks'
import { __ } from '../data/translation'
import { pluginSettingsTabs } from '../ia/plugins'
import { settings } from '../ia/settings'
import { settingsChips } from '../ia/settingsChips'
import { hasShops } from '../ia/shopsTab'
import { useIsMobile } from '../utils/useIsMobile'

const isMobile = useIsMobile()
const { chips, moreGroups } = settingsChips()
const pluginTabs = pluginSettingsTabs()

const tab = computed(() => settings.tab)

// On a phone the row of parts is wider than the screen: the one that is open is brought into view.
const phoneChips = ref(null)
watch(
  [tab, phoneChips],
  () => phoneChips.value?.querySelector('[aria-current="true"]')?.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'instant' }),
  { flush: 'post' },
)

// What the chip says for a part that lives under « More »: its own name, so the page is never unnamed.
const moreTab = computed(() => moreGroups.flatMap((group) => group.tabs).find((item) => item.value === tab.value))
const moreOptions = computed(() =>
  moreGroups.map((group) => ({
    group: group.group,
    hideLabel: !group.group,
    options: group.tabs.map((item) => ({ label: item.label, onClick: () => (settings.tab = item.value) })),
  })),
)

// Loaded as the page opens, so a failing endpoint shows its red dot on the chip before its part is visited.
onMounted(() => {
  webhookStore.loadOnce()
  if (hasShops) loadShopsOnce()
})
// The number of shops, and the business accounts waiting for an answer.
const CHIP_COUNTS = { shops: 'shops', b2b: 'requests' }
const chipCount = (chip) => shopsPage.value?.totals?.[CHIP_COUNTS[chip.value]] ?? 0

// The panels written for the old window each take `active`: they fetch when they become the shown part, not before.
const PANELS = {
  shops: () => ({ is: NeoShopsSettings }),
  general: () => ({ is: GeneralSettings }),
  domains: () => ({ is: CloudSettingsPanel, props: { panel: 'domains', onClose: refreshDomains, active: undefined } }),
  markets: () => ({ is: MarketsSettings }),
  languages: () => ({ is: LanguagesSettings }),
  emails: () => ({ is: CustomerEmailsSettings }),
  payments: () => ({ is: NeoPaymentsSettings, props: { store: paymentIntegrations } }),
  shipping: () => ({ is: NeoDeliverySettings }),
  pickup: () => ({ is: LocationsSettings }),
  stock: () => ({ is: StockSettings }),
  checkout: () => ({ is: CheckoutSettings }),
  taxes: () => ({ is: TaxSettings }),
  wholesale: () => ({ is: NeoWholesaleSettings }),
  analytics: () => ({ is: AppsSettings }),
  plugins: () => ({ is: PluginsSettings }),
  webhooks: () => ({ is: WebhooksSettings }),
  'ai-agents': () => ({ is: AiAgentsSettings }),
  billing: () => ({ is: CloudSettingsPanel, props: { panel: 'billing', onClose: refreshBilling, active: undefined } }),
  advanced: () => ({ is: AdvancedSettings }),
}

const panel = computed(() => {
  const pluginTab = pluginTabs.find((item) => item.value === tab.value)
  if (pluginTab) return { is: PluginSettingsPanel, props: { entry: pluginTab.entry } }
  return (PANELS[tab.value] ?? PANELS.general)()
})
</script>

<template>
  <AppPageHeader :title="__('Settings', null, 'Shop tab')">
    <template v-if="settingsHeadAction" #actions>
      <Button variant="solid" theme="gray" icon-left="lucide-plus" :label="settingsHeadAction.label" @click="settingsHeadAction.run()" />
    </template>
    <template v-if="!isMobile" #row>
      <nav class="neo-chips" :aria-label="__('Settings')">
        <button
          v-for="chip in chips"
          :key="chip.value"
          type="button"
          class="neo-chip"
          :aria-current="tab === chip.value ? 'true' : undefined"
          @click="settings.tab = chip.value"
        >
          {{ chip.label }}
          <span v-if="chipCount(chip)" class="neo-count">{{ chipCount(chip) }}</span>
          <span v-if="chip.value === 'webhooks' && webhookStore.hasFailingWebhook.value" class="neo-chip__dot" role="img" :aria-label="__('A webhook is failing')" />
        </button>
        <Dropdown v-if="moreOptions.length" :options="moreOptions" align="start">
          <button type="button" class="neo-chip" :aria-current="moreTab ? 'true' : undefined">
            {{ moreTab ? moreTab.label : __('More') }}
            <span class="lucide-chevron-down size-3.5" aria-hidden="true" />
          </button>
        </Dropdown>
      </nav>
    </template>
  </AppPageHeader>

  <div class="neo-settings-page px-6 pb-32 pt-3 max-sm:px-3 max-sm:pt-5">
    <!-- A phone has no head row: the parts are one list of chips on top of the page. -->
    <nav v-if="isMobile" ref="phoneChips" class="neo-chips mb-4" :aria-label="__('Settings')">
      <button
        v-for="chip in chips"
        :key="chip.value"
        type="button"
        class="neo-chip"
        :aria-current="tab === chip.value ? 'true' : undefined"
        @click="settings.tab = chip.value"
      >
        {{ chip.label }}
      </button>
      <Dropdown v-if="moreOptions.length" :options="moreOptions" align="start">
        <button type="button" class="neo-chip" :aria-current="moreTab ? 'true' : undefined">
          {{ moreTab ? moreTab.label : __('More') }}
          <span class="lucide-chevron-down size-3.5" aria-hidden="true" />
        </button>
      </Dropdown>
    </nav>

    <!-- KeepAlive: a part left for another keeps what was typed in it, as the hidden panels of the window did. -->
    <!-- The Frappe Cloud panels are left out: they refresh billing and domains each time they open. -->
    <KeepAlive exclude="CloudSettingsPanel">
      <component :is="panel.is" :key="tab" v-bind="{ active: true, ...panel.props }" />
    </KeepAlive>
  </div>
</template>
