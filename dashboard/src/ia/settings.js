import { watch } from 'vue'
import { settings as settingsState } from './settingsRoute'
import { canBuildCustomPlugins, isAdmin, isMcpSettingsAvailable } from '../data/boot'
import { isCloudBillingAvailable } from '../data/cloudBilling'
import { isCloudDomainsAvailable } from '../data/cloudDomains'
import { __ } from '../data/translation'
import { pluginSettingsTabs } from './plugins'
import { GIFT_CARDS, LOYALTY, NOT_OFFERED, RETURNS, STOCK } from './neoSettingsTabs' // //// Neoffice
import { hasShops } from './shopsTab' // //// Neoffice — see SETTINGS_TABS

export { openSettings, settings } from './settingsRoute'

// Hidden panels stay mounted; reset drill-in state on close so it cannot leak into the next visit.
export function onSettingsClose(reset) {
  watch(
    () => settingsState.open,
    (isOpen) => {
      if (!isOpen) reset()
    },
  )
}

const ALL_TABS = [
  {
    value: 'profile',
    group: 'account',
    label: __('Profile'),
    icon: 'lucide-circle-user-round',
    keywords: ['profile', 'account', 'my name', 'photo', 'avatar', 'password', 'change password'],
  },
  //// Neoffice — the shops of neoffice_theme, on top of the store's own parts
  ...(hasShops
    ? [
        {
          value: 'shops',
          group: 'store',
          label: __('Shops'),
          icon: 'lucide-store',
          keywords: ['shop', 'shops', 'domain', 'website', 'b2b', 'price list', 'catalogue', 'maintenance', 'open', 'close'], //// Neoffice — closed for a while
        },
      ]
    : []),
  {
    value: 'general',
    group: 'store',
    label: __('General'),
    icon: 'lucide-settings', // //// Neoffice — the shop's drawing is the one of « Shops », just above
    keywords: ['store', 'shop', 'name', 'address', 'currency', 'timezone', 'contact', 'company'],
  },
  ...(isCloudDomainsAvailable
    ? [
        {
          value: 'domains',
          group: 'store',
          label: __('Domains'),
          icon: 'lucide-link-2',
          keywords: ['domain', 'custom domain', 'dns', 'ssl', 'certificate', 'url', 'address', 'frappe cloud'],
        },
      ]
    : []),
  {
    value: 'markets',
    group: 'store',
    label: __('Markets'),
    icon: 'lucide-globe',
    keywords: ['market', 'markets', 'country', 'countries', 'currency', 'price list', 'region', 'international', 'tax'],
  },
  {
    value: 'languages',
    group: 'store',
    label: __('Languages'),
    icon: 'lucide-languages',
    keywords: ['language', 'languages', 'locale', 'default language', 'publish', 'right to left', 'rtl', 'arabic'],
  },
  {
    value: 'emails',
    group: 'store',
    label: __('Emails'),
    icon: 'lucide-mail',
    keywords: ['email', 'emails', 'notification', 'template', 'order confirmation', 'cancellation', 'back in stock', 'sign-in code', 'test email', 'abandoned checkout', 'recovery', 'notice', 'late payment', 'quote request'], //// Neoffice — the last three: NeoNoticeSettings.vue
  },
  {
    value: 'users',
    group: 'store',
    label: __('Users'),
    icon: 'lucide-users',
    keywords: ['user', 'users', 'team', 'staff', 'member', 'invite', 'invitation', 'access'],
  },
  {
    value: 'payments',
    group: 'selling',
    label: __('Payments'),
    icon: 'lucide-credit-card',
    // //// Neoffice — the words of the methods the shop offers (hooks.py, payment_connectors).
    keywords: ['stripe', 'payrexx', 'wallee', 'twint', 'bank transfer', 'invoice', 'card', 'keys', 'gateway', 'checkout', 'cash on delivery', 'cod', 'refund'],
  },
  {
    value: 'shipping',
    group: 'selling',
    label: __('Shipping'),
    icon: 'lucide-truck',
    keywords: ['carrier', 'shiprocket', 'aftership', 'rates', 'courier', 'delivery', 'tracking', 'free shipping'],
  },
  {
    value: 'pickup',
    group: 'selling',
    label: __('Pickup locations'),
    icon: 'lucide-map-pin',
    // //// Neoffice — paid on the spot, its hours, its preparation time
    keywords: ['pickup', 'warehouse', 'collect', 'store pickup', 'branch', 'address', 'pay at pickup', 'opening hours', 'preparation time'],
  },
  RETURNS, // //// Neoffice — upstream has one field of it, in the checkout
  STOCK, // //// Neoffice
  {
    value: 'checkout',
    group: 'selling',
    label: __('Checkout flow'), // //// Neoffice — not "Paiement", which reads like « Paiements » next to it.
    icon: 'lucide-shopping-cart',
    keywords: ['checkout', 'guest', 'guest checkout', 'order link', 'track order', 'without account', 'abandoned checkout', 'recovery email', 'quote', 'quotes', 'quotation', 'validity'], // //// Neoffice — the quotes are set there, the returns no longer
  },
  {
    value: 'taxes',
    group: 'selling',
    label: __('Taxes'),
    icon: 'lucide-percent',
    keywords: ['tax', 'taxes', 'gst', 'vat', 'gstin', 'hsn', 'sac', 'invoice', 'inclusive', 'exclusive', 'india compliance'],
  },
  {
    value: 'wholesale',
    group: 'selling',
    label: __('Wholesale'),
    icon: 'lucide-building-2',
    keywords: ['b2b', 'wholesale', 'business', 'trade', 'po number', 'purchase order', 'price list', 'approval'],
  },
  LOYALTY, // //// Neoffice
  GIFT_CARDS, // //// Neoffice — ours, in the place of upstream's tab: its own gift card engine is not in service
  {
    value: 'commera-cloud',
    group: 'connections',
    label: 'Commera Cloud',
    icon: 'lucide-cloud',
    keywords: ['commera cloud', 'cloud', 'services', 'plan', 'limits', 'usage', 'push notifications', 'whatsapp', 'amazon', 'seller central', 'marketplace'],
  },
  {
    value: 'analytics',
    group: 'connections',
    label: __('Analytics & pixels'),
    icon: 'lucide-chart-line',
    //// Neoffice — the tab opens Google Merchant too: its words find it
    keywords: ['ga4', 'google analytics', 'pixel', 'tracking', 'meta', 'apps', 'integrations', 'google merchant', 'google shopping', 'product feed'],
  },
  {
    value: 'plugins',
    group: 'connections',
    label: __('Plugins'),
    icon: 'lucide-blocks',
    keywords: ['plugins', 'apps', 'installed', 'deliveries', 'failed', 'retry', ...(canBuildCustomPlugins ? ['custom plugin', 'studio'] : [])],
  },
  {
    value: 'webhooks',
    group: 'connections',
    label: __('Webhooks'),
    icon: 'lucide-webhook',
    keywords: ['webhooks', 'headless', 'storefront', 'events', 'endpoint', 'signing secret', 'hmac', 'integration'],
  },
  // Built-in MCP shipped with Frappe v16 and lives on System Settings (System Manager only).
  ...(isMcpSettingsAvailable
    ? [
        {
          value: 'ai-agents',
          group: 'connections',
          label: __('AI agents'),
          icon: 'lucide-bot',
          keywords: ['ai', 'agents', 'mcp', 'claude', 'chatgpt', 'model context protocol', 'instructions', 'server'],
        },
      ]
    : []),
  ...pluginSettingsTabs().map((tab) => ({ ...tab, group: 'installed-plugins' })),
  // Only on a Frappe Cloud v2 site for System Managers; elsewhere /settings/billing falls back to General.
  ...(isCloudBillingAvailable
    ? [
        {
          value: 'billing',
          group: 'system',
          label: __('Plan & billing'),
          icon: 'lucide-receipt',
          keywords: ['billing', 'plan', 'subscription', 'invoice', 'payment method', 'trial', 'frappe cloud'],
        },
      ]
    : []),
  {
    value: 'advanced',
    group: 'system',
    label: __('Advanced'),
    icon: 'lucide-sliders-horizontal',
    keywords: ['developer', 'api', 'reset', 'danger', 'cache', 'debug'],
  },
  {
    value: 'about',
    group: 'system',
    label: __('About'),
    icon: 'lucide-info',
    keywords: ['about', 'version', 'changelog', 'release', 'documentation', 'help', 'issue', 'bug', 'erpnext', 'frappe'],
  },
]

//// Neoffice — upstream says « and SearchPalette »: the palette is gone, the search is the shell's bar (ShellSearch.vue)
// Single source of truth for AppSettingsDialog sidebar nav, router validation, and the search bar.
const LIMITED_TABS = canBuildCustomPlugins ? ['profile', 'plugins'] : ['profile']
// //// Neoffice — NOT_OFFERED: upstream's profile, users, « About » and Commera Cloud
export const SETTINGS_TABS = ALL_TABS.filter((tab) => (isAdmin || LIMITED_TABS.includes(tab.value)) && !NOT_OFFERED.includes(tab.value))

export const SETTINGS_NAV_GROUPS = [
  { id: 'account', label: __('Account') },
  { id: 'store', label: __('Store') },
  { id: 'selling', label: __('Selling') },
  { id: 'connections', label: __('Connections') },
  { id: 'installed-plugins', label: __('App plugins') },
  { id: 'system', divider: true },
]
  .map((group) => ({ ...group, tabs: SETTINGS_TABS.filter((tab) => tab.group === group.id) }))
  .filter((group) => group.tabs.length)
