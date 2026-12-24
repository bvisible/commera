<script setup>
import { computed, ref, watch } from 'vue' // //// Neoffice — `ref`
import { Button, SettingsBody } from 'frappe-ui'
import SettingsPanelHeader from './SettingsPanelHeader.vue'
import EmptyState from '../EmptyState.vue'
import SettingsFieldRows from './SettingsFieldRows.vue'
import SettingsSkeleton from './SettingsSkeleton.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { useSettingsAutosave } from '../../data/useSettingsAutosave'
import { __ } from '../../data/translation'
//// Neoffice — Google Merchant: its line here, and its own page in the same window
import { onSettingsClose } from '../../ia/settings'
import NeoGoogleMerchantLine from './NeoGoogleMerchantLine.vue'
import NeoGoogleMerchantSettings from './NeoGoogleMerchantSettings.vue'
import NeoSearchEngineLines from './NeoSearchEngineLines.vue' //// Neoffice — telling the engines of a change, and the sitemap
////

const props = defineProps({
  active: { type: Boolean, default: false },
})

//// Neoffice — see the imports
const isMerchantOpen = ref(false)
onSettingsClose(() => (isMerchantOpen.value = false))
////

const PLAIN_FIELDS = [
  'enable_first_party',
  'enable_ga4',
  'ga4_measurement_id',
  'ga4_property_id',
  'enable_facebook',
  'fb_pixel_id',
]

const SECRET_FIELDS = ['ga4_service_account_json', 'fb_access_token']

const analytics = useAdminRead('analytics.get_analytics_settings', { immediate: false })
const save = useAdminAction('analytics.save_analytics_settings')

const { values, adopt, set, commit } = useSettingsAutosave(save)

// A secret is never returned, so it starts blank on every load and blank means "keep it".
function blankSecrets() {
  return Object.fromEntries(SECRET_FIELDS.map((fieldname) => [fieldname, '']))
}

function plainFields(data) {
  return Object.fromEntries(PLAIN_FIELDS.map((fieldname) => [fieldname, data[fieldname]]))
}

function adoptSettings(data) {
  adopt({ ...plainFields(data), ...blankSecrets() })
}

watch(
  () => analytics.data,
  (data) => data && adoptSettings(data),
  { immediate: true },
)

watch(
  () => props.active,
  (isActive) => isActive && !analytics.isFinished && analytics.reload(),
  { immediate: true },
)

const groups = computed(() => [
  {
    label: __('This store'),
    fields: [
      {
        fieldname: 'enable_first_party',
        label: __('Track visits in Commera'),
        fieldtype: 'Check',
        description: __('Powers the Storefront report. Nothing leaves this site.'),
      },
    ],
  },
  {
    label: 'Google Analytics 4',
    logo: 'ga4',
    toggle: { fieldname: 'enable_ga4', label: __('Send events to GA4'), fieldtype: 'Check' },
    fields: [
      {
        fieldname: 'ga4_measurement_id',
        label: __('Measurement ID'),
        fieldtype: 'Data',
        description: __('Starts with G-. In GA4 it is under Admin, Data streams.'),
      },
      {
        fieldname: 'ga4_property_id',
        label: __('Property ID'),
        fieldtype: 'Data',
        description: __('The numeric property, used to read reports back out of GA4.'),
      },
      {
        fieldname: 'ga4_service_account_json',
        label: __('Service account JSON'),
        fieldtype: 'Data',
        is_secret: true,
        is_set: Boolean(analytics.data?.ga4_service_account_json_is_set),
      },
    ],
  },
  {
    //// Neoffice — "Meta" alone is a word of another app's French ("Métadonnées"); the brand keeps its name this way.
    label: 'Meta (Facebook)',
    logo: 'meta',
    toggle: { fieldname: 'enable_facebook', label: __('Send events to Meta'), fieldtype: 'Check' },
    fields: [
      { fieldname: 'fb_pixel_id', label: __('Pixel ID'), fieldtype: 'Data' },
      {
        fieldname: 'fb_access_token',
        label: __('Access token'),
        fieldtype: 'Data',
        is_secret: true,
        is_set: Boolean(analytics.data?.fb_access_token_is_set),
      },
    ],
  },
])

// A blank secret means "keep the stored one", so it is never submitted. `is_set` comes from the
// loaded settings, not the save's answer, so a new credential reads as missing until a re-read.
async function commitField(fieldname, value, label) {
  const isSecret = SECRET_FIELDS.includes(fieldname)
  await commit(fieldname, value, label, (saved) =>
    isSecret ? analytics.reload() : adopt(plainFields(saved)),
  )
}
</script>

<template>
  <!-- //// Neoffice — the page of Google Merchant, in place of the tab until « Back » -->
  <NeoGoogleMerchantSettings v-if="isMerchantOpen" @back="isMerchantOpen = false" />

  <SettingsPanelHeader
    v-if="!isMerchantOpen"
    :title="__('Analytics & pixels')"
    :description="__('The analytics and marketing services this store reports to.')"
  />

  <!-- //// Neoffice — hidden while the page of Google Merchant is open -->
  <SettingsBody v-if="!isMerchantOpen" v-scroll-fade>
    <!-- The refusal itself is already toasted by useAdminRead. This says why the panel is empty:
         only a permission refusal is about the role, anything else is worth another try. -->
    <EmptyState
      v-if="analytics.error?.type === 'PermissionError'"
      compact
      icon="lucide-lock"
      :title="__('Hidden from your role')"
      :description="__('These credentials are only visible to a System Manager.')"
    />
    <EmptyState
      v-else-if="analytics.error"
      compact
      icon="lucide-triangle-alert"
      :title="__('Analytics settings could not be loaded')"
      :description="errorMessage(analytics.error)"
    >
      <Button :label="__('Try again')" :loading="analytics.loading" @click="analytics.reload()" />
    </EmptyState>

    <SettingsSkeleton v-else-if="!analytics.data" :rows="6" />

    <div v-else class="divide-y divide-outline-gray-1">
      <SettingsFieldRows :groups="groups" :values="values" @update="set" @commit="commitField" />
      <!-- //// Neoffice -->
      <NeoGoogleMerchantLine :active="active" @configure="isMerchantOpen = true" />
      <NeoSearchEngineLines :active="active" />
    </div>
  </SettingsBody>
</template>
