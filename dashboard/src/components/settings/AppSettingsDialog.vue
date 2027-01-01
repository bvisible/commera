<script setup>
import { computed, reactive, ref, watch } from 'vue' //// Neoffice — reactive: see `seen`
import { ConfigProvider } from 'reka-ui'
import { direction, isAdmin, isMcpSettingsAvailable } from '../../data/boot'
import {
  Avatar,
  Button,
  Icon,
  SettingsContent,
  SettingsDialog,
  SettingsNavGroup,
  SettingsNavItem,
  SettingsPanel,
  SettingsSidebar,
} from 'frappe-ui'
import AboutSettings from './AboutSettings.vue'
import AdvancedSettings from './AdvancedSettings.vue'
import AiAgentsSettings from './AiAgentsSettings.vue'
import AppsSettings from './AppsSettings.vue'
import CloudSettingsPanel from './CloudSettingsPanel.vue'
//// Neoffice — upstream's CashOnDeliverySettings, B2BSettings and GiftCardSettings are not here: our delivery, wholesale and gift
//// card parts hold what they set.
import CheckoutSettings from './CheckoutSettings.vue'
import CommeraCloudSettings from './cloud/CommeraCloudSettings.vue'
import CustomerEmailsSettings from './CustomerEmailsSettings.vue'
import ProfileSettings from './profile/ProfileSettings.vue'
import PluginSettingsPanel from './PluginSettingsPanel.vue'
import GeneralSettings from './GeneralSettings.vue'
import PluginsSettings from './PluginsSettings.vue'
import LanguagesSettings from './LanguagesSettings.vue'
import LocationsSettings from './LocationsSettings.vue'
import StockSettings from './StockSettings.vue' // //// Neoffice — the store and supplier stocks
import MarketsSettings from './markets/MarketsSettings.vue'
//// Neoffice — the shops, and payments, delivery and wholesale said shop by shop: they stand in for upstream's IntegrationTabPanel,
//// ShippingSections and B2BSettings, which they still open for what they do not hold.
import NeoDeliverySettings from './NeoDeliverySettings.vue'
import NeoGiftCardSettings from './NeoGiftCardSettings.vue'
import NeoLoyaltySettings from './NeoLoyaltySettings.vue'
import NeoPaymentsSettings from './NeoPaymentsSettings.vue'
import NeoShopsSettings from './NeoShopsSettings.vue'
import NeoWholesaleSettings from './NeoWholesaleSettings.vue'
import ReturnSettings from './ReturnSettings.vue' //// Neoffice
import TaxSettings from './TaxSettings.vue'
import UsersSettings from './users/UsersSettings.vue'
import WebhooksSettings from './webhooks/WebhooksSettings.vue'
import { isCloudBillingAvailable, refreshBilling } from '../../data/cloudBilling'
import { isCloudDomainsAvailable, refreshDomains } from '../../data/cloudDomains'
import { paymentIntegrations } from '../../data/integrations'
import { useInlineRead } from '../../data/api'
import { loadShopsOnce, shopsPage } from '../../data/shops' //// Neoffice
import { personName } from '../../data/users'
import { webhookStore } from '../../data/webhooks'
import { pluginSettingsTabs } from '../../ia/plugins'
import { SETTINGS_NAV_GROUPS, settings } from '../../ia/settings'
import { hasShops } from '../../ia/shopsTab' //// Neoffice
import { useIsMobile } from '../../utils/useIsMobile'

const pluginTabs = pluginSettingsTabs()

// On a phone the dialog is a full-screen list of sections, then one section at a time.
const isMobile = useIsMobile()
const tab = computed({
  get: () => (isMobile.value ? settings.pickedTab : settings.tab),
  set: (value) => (settings.tab = value),
})

const profile = useInlineRead('settings.get_profile')

const isCloudOverlayOpen = ref(false)

// Cloud has its own layer stack; ignoring its close preserves its menu event handling.
function setOpen(isOpen) {
  if (!isOpen && isCloudOverlayOpen.value) return
  settings.open = isOpen
}

function goBack() {
  if (settings.pickedTab) settings.tab = ''
  else settings.open = false
}

// Load webhooks when the dialog opens so a failing endpoint still surfaces its red dot.
watch(
  () => settings.open,
  (isOpen) => {
    if (!isOpen) return
    //// Neoffice — the profile is not read: its tab is not offered (NOT_OFFERED, ia/neoSettingsTabs.js)
    if (!isAdmin) return
    webhookStore.loadOnce()
    if (hasShops) loadShopsOnce() //// Neoffice — the figures beside « Shops » and « Wholesale »
  },
  { immediate: true },
)

//// Neoffice — the fork's parts are made on their first visit, then kept, as upstream's are: opening one part does not read them all.
const seen = reactive({})
const isShown = (part) => settings.open && settings.tab === part
watch(() => settings.open && settings.tab, (part) => part && (seen[part] = true), { immediate: true })
//// Neoffice — how many shops, and how many business accounts wait for an answer.
const NAV_COUNTS = { shops: 'shops', wholesale: 'requests' }
const navCount = (part) => shopsPage.value?.totals?.[NAV_COUNTS[part]] ?? 0
</script>

<template>
  <!-- Reka defaults teleported tabs to ltr; provide direction for layout and keyboard navigation. -->
  <ConfigProvider :dir="direction">
    <!-- Hidden panels read admin data as they mount, so a builder who is no admin gets only the open one. -->
    <SettingsDialog
      :open="settings.open"
      v-model:tab="tab"
      :unmount-on-hide="!isAdmin"
      @update:open="setOpen"
    >
      <template #title>{{ __('Commera settings') }}</template>

      <header class="flex h-12 shrink-0 items-center gap-1 border-b border-outline-gray-1 px-2 sm:hidden">
        <Button
          variant="ghost"
          size="lg"
          icon="lucide-chevron-left"
          class="rtl:-scale-x-100"
          :aria-label="settings.pickedTab ? __('Back') : __('Close')"
          @click="goBack"
        />
        <!-- //// Neoffice — « Réglages » (msgctxt): the bare word takes the desk's « Paramètres », the settings of the whole ERP. -->
        <h2 aria-hidden="true" class="text-lg-semibold text-ink-gray-8">{{ __('Settings', null, 'Commera') }}</h2>
      </header>

      <SettingsSidebar
        class="sm:rtl:border-r-0 sm:rtl:border-l max-sm:max-h-none max-sm:flex-1 max-sm:border-b-0 max-sm:[&_[role=tab]]:h-10"
        :class="{ 'max-sm:hidden': settings.pickedTab }"
      >
        <!-- //// Neoffice — the window's name, in the brand's face; upstream keeps it for screen readers (#title above). -->
        <p class="commera-settings-name max-sm:hidden" aria-hidden="true">{{ __('Settings', null, 'Commera') }}</p>
        <SettingsNavGroup
          v-for="group in SETTINGS_NAV_GROUPS"
          :key="group.id"
          :label="isMobile && group.id === 'account' ? '' : group.label"
          :class="{ 'border-t border-outline-gray-1 pt-3': group.divider }"
        >
          <template v-for="item in group.tabs" :key="item.value">
            <SettingsNavItem
              v-if="isMobile && item.value === 'profile' && profile.data"
              :value="item.value"
              class="!h-auto !gap-3 py-2"
            >
              <template #prefix>
                <Avatar size="2xl" :image="profile.data.user_image" :label="personName(profile.data)" />
              </template>
              <span class="block truncate text-lg-semibold text-ink-gray-9">{{ personName(profile.data) }}</span>
              <span class="mt-0.5 block truncate text-base text-ink-gray-6">{{ profile.data.email }}</span>
              <template #suffix>
                <span class="lucide-chevron-right size-4 text-ink-gray-5 rtl:-scale-x-100" aria-hidden="true" />
              </template>
            </SettingsNavItem>
            <SettingsNavItem v-else :value="item.value">
              <template #prefix>
                <Icon v-if="item.entry" :name="item.icon" class="size-4" />
                <span v-else :class="[item.icon, 'size-4']" aria-hidden="true" />
              </template>
              {{ item.label }}
              <template v-if="item.value === 'webhooks' && webhookStore.hasFailingWebhook.value" #suffix>
                <span class="size-2 rounded-full bg-surface-red-7" role="img" :aria-label="__('A webhook is failing')" />
              </template>
              <!-- //// Neoffice — see navCount -->
              <template v-else-if="navCount(item.value)" #suffix>
                <span class="neo-count">{{ navCount(item.value) }}</span>
              </template>
            </SettingsNavItem>
          </template>
        </SettingsNavGroup>
      </SettingsSidebar>

      <!-- min-w-0 on the column and every panel: frappe-ui gives them `flex-1` with no
           min-width, so below ~780px the right-hand controls are clipped clean off. -->
      <!-- //// Neoffice — neo-settings-page: fields, buttons and switches at the design system's sizes (neoffice/controls.css). -->
      <SettingsContent class="commera-settings neo-settings-page min-w-0" :class="{ 'max-sm:hidden': !settings.pickedTab }">
        <!-- //// Neoffice — the cross: upstream's window closes by Escape or a click beside it alone. A phone has its arrow above. -->
        <button type="button" class="commera-settings-close max-sm:hidden" :aria-label="__('Close')" @click="setOpen(false)">
          <span class="lucide-x size-[18px]" aria-hidden="true" />
        </button>

        <SettingsPanel value="profile" class="min-w-0">
          <ProfileSettings :request="profile" />
        </SettingsPanel>

        <!-- //// Neoffice — the shops, first of the store's parts (ia/shopsTab.js). -->
        <SettingsPanel v-if="hasShops" value="shops" class="min-w-0">
          <NeoShopsSettings v-if="seen.shops" :active="isShown('shops')" />
        </SettingsPanel>

        <SettingsPanel value="general" class="min-w-0">
          <GeneralSettings :active="settings.open && settings.tab === 'general'" />
        </SettingsPanel>

        <!-- Unmount Cloud on close so it refreshes billing and domain state on return. -->
        <SettingsPanel v-if="isCloudDomainsAvailable" value="domains" class="min-w-0">
          <CloudSettingsPanel
            v-if="settings.open && tab === 'domains'"
            v-model:overlay-open="isCloudOverlayOpen"
            panel="domains"
            :on-close="refreshDomains"
          />
        </SettingsPanel>

        <SettingsPanel value="markets" class="min-w-0">
          <MarketsSettings :active="settings.open && settings.tab === 'markets'" />
        </SettingsPanel>

        <SettingsPanel value="languages" class="min-w-0">
          <LanguagesSettings :active="settings.open && settings.tab === 'languages'" />
        </SettingsPanel>

        <SettingsPanel value="emails" class="min-w-0">
          <CustomerEmailsSettings :active="settings.open && settings.tab === 'emails'" />
        </SettingsPanel>

        <SettingsPanel value="users" class="min-w-0">
          <UsersSettings :active="settings.open && settings.tab === 'users'" />
        </SettingsPanel>

        <SettingsPanel value="payments" class="min-w-0">
          <!-- //// Neoffice — one list for every shop (upstream: IntegrationTabPanel). -->
          <NeoPaymentsSettings v-if="seen.payments" :store="paymentIntegrations" :active="isShown('payments')" />
        </SettingsPanel>

        <SettingsPanel value="shipping" class="min-w-0">
          <!-- //// Neoffice — one list for every shop (upstream: ShippingSections, one window away). -->
          <NeoDeliverySettings v-if="seen.shipping" :active="isShown('shipping')" />
        </SettingsPanel>

        <SettingsPanel value="pickup" class="min-w-0">
          <LocationsSettings :active="settings.open && settings.tab === 'pickup'" />
        </SettingsPanel>

        <!-- //// Neoffice --> <SettingsPanel value="returns" class="min-w-0"><ReturnSettings v-if="seen.returns" :active="isShown('returns')" /></SettingsPanel>

        <!-- //// Neoffice — the store and supplier stocks. -->
        <SettingsPanel value="stock" class="min-w-0">
          <StockSettings :active="settings.open && settings.tab === 'stock'" />
        </SettingsPanel>

        <SettingsPanel value="checkout" class="min-w-0">
          <CheckoutSettings :active="settings.open && settings.tab === 'checkout'" />
        </SettingsPanel>

        <SettingsPanel value="taxes" class="min-w-0">
          <TaxSettings :active="settings.open && settings.tab === 'taxes'" />
        </SettingsPanel>

        <SettingsPanel value="wholesale" class="min-w-0">
          <!-- //// Neoffice — what changes from one customer group to the next (upstream: B2BSettings). -->
          <NeoWholesaleSettings v-if="seen.wholesale" :active="isShown('wholesale')" />
        </SettingsPanel>

        <!-- //// Neoffice — two parts of ours: the points, and what the gift card looks like. -->
        <SettingsPanel value="loyalty" class="min-w-0">
          <NeoLoyaltySettings v-if="seen.loyalty" :active="isShown('loyalty')" />
        </SettingsPanel>

        <SettingsPanel value="gift-cards" class="min-w-0">
          <!-- //// Neoffice — ours, see above -->
          <NeoGiftCardSettings v-if="seen['gift-cards']" :active="isShown('gift-cards')" />
        </SettingsPanel>

        <SettingsPanel value="commera-cloud" class="min-w-0">
          <CommeraCloudSettings :active="settings.open && settings.tab === 'commera-cloud'" />
        </SettingsPanel>

        <SettingsPanel value="analytics" class="min-w-0">
          <AppsSettings :active="settings.open && settings.tab === 'analytics'" />
        </SettingsPanel>

        <SettingsPanel value="plugins" class="min-w-0">
          <PluginsSettings :active="settings.open && settings.tab === 'plugins'" />
        </SettingsPanel>

        <SettingsPanel value="webhooks" class="min-w-0">
          <WebhooksSettings :active="settings.open && settings.tab === 'webhooks'" />
        </SettingsPanel>

        <SettingsPanel v-if="isMcpSettingsAvailable" value="ai-agents" class="min-w-0">
          <AiAgentsSettings :active="settings.open && settings.tab === 'ai-agents'" />
        </SettingsPanel>

        <SettingsPanel v-for="tab in pluginTabs" :key="tab.value" :value="tab.value" class="min-w-0">
          <PluginSettingsPanel :entry="tab.entry" :active="settings.open && settings.tab === tab.value" />
        </SettingsPanel>

        <SettingsPanel v-if="isCloudBillingAvailable" value="billing" class="min-w-0">
          <CloudSettingsPanel
            v-if="settings.open && tab === 'billing'"
            v-model:overlay-open="isCloudOverlayOpen"
            panel="billing"
            :on-close="refreshBilling"
          />
        </SettingsPanel>

        <SettingsPanel value="advanced" class="min-w-0">
          <AdvancedSettings :active="settings.open && settings.tab === 'advanced'" />
        </SettingsPanel>

        <SettingsPanel value="about" class="min-w-0">
          <AboutSettings :active="settings.open && settings.tab === 'about'" />
        </SettingsPanel>
      </SettingsContent>
    </SettingsDialog>
  </ConfigProvider>
</template>

<style>
/* The mobile dialog needs viewport height and no desktop gutters or panel insets. */
@media (max-width: 639.98px) {
  .dialog-scroll-container > div:has(.commera-settings) {
    min-height: 100dvh;
    justify-content: flex-start;
    padding: 0;
  }

  .dialog-content:has(.commera-settings) {
    margin: 0;
    border-radius: 0;
  }

  /* frappe-ui's SettingsRow is always side by side; a row with a full-size control stacks,
     like buzz's settings, so the label keeps the width. */
  .commera-settings .gap-8.py-3\.5:has(.sm\:w-72, .sm\:w-40) {
    flex-direction: column;
    align-items: stretch;
    gap: 0.5rem;
  }

  /* //// Neoffice — a row whose button is a sentence ("Edit business details" in French) pushed it off the screen: it goes under
     its label, while a switch stays beside it. */
  .commera-settings .gap-8.py-3\.5:not(:has(.sm\:w-72, .sm\:w-40)) {
    flex-wrap: wrap;
    row-gap: 0.5rem;
  }

  .commera-settings .gap-8.py-3\.5:not(:has(.sm\:w-72, .sm\:w-40)) > .min-w-0.flex-1 {
    flex: 1 1 12rem;
  }

  /* SettingsHeader's actions never shrink, so three of them crush the title; wrap them under it. */
  .commera-settings .items-start.justify-between.gap-4 {
    flex-wrap: wrap;
  }

  .commera-settings .items-start.justify-between.gap-4 > .min-w-0.flex-col {
    flex: 1 1 12rem;
  }

  .commera-settings .items-start.justify-between.gap-4 > .shrink-0 {
    flex-wrap: wrap;
  }

  .commera-settings .px-\[4\.4rem\] {
    padding-inline: 1rem;
  }

  .commera-settings .px-\[4\.4rem\].pt-10 {
    padding-top: 1.25rem;
  }
}

/* The menu stands beside the page here, so wide margins would leave a page narrower than a phone. */
@media (min-width: 640px) and (max-width: 767.98px) {
  .commera-settings .px-\[4\.4rem\] {
    padding-inline: 1.5rem;
  }
}
</style>
