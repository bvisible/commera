<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Alert, Badge, Button, Select, SettingsBody, SettingsRow, Switch, TextInput, toast } from 'frappe-ui'
import SettingsPanelHeader from './SettingsPanelHeader.vue'
import EmptyState from '../EmptyState.vue'
import SettingsSkeleton from './SettingsSkeleton.vue'
import {
  abandonedCheckoutActions,
  RECOVERY_AUDIENCE_OPTIONS,
  RECOVERY_DELAY_OPTIONS,
} from '../../data/abandonedCheckouts'
import { useAdminRead } from '../../data/api'
// //// Neoffice — the recovery emails need Frappe 16's automation engine; who may ask for a quote, and its row of the menu.
import { b2bEnabled, b2bQuotesEnabled, canUseAutomations } from '../../data/boot'
import { pendingCustomerEmail } from '../../data/customerEmails'
import { errorMessage } from '../../data/errors'
import { agreesToPublish } from '../../utils/agreesToPublish' //// Neoffice
import { __ } from '../../data/translation'
import { useSettingsTab } from '../../data/useSettingsTab'
import { settings as settingsDialog } from '../../ia/settings'

const props = defineProps({
  // Opening the tab should fetch; switching away and back should not.
  active: { type: Boolean, default: false },
})

const router = useRouter()
const { settings, save, values, commit } = useSettingsTab('checkout', () => props.active)
const recoveryRequest = useAdminRead('abandoned_checkouts.get_recovery_settings', { immediate: false })
const recovery = ref(null)
const savingRecovery = ref(false)

watch(
  () => props.active,
  (isActive) => {
    if (isActive && !recoveryRequest.loading) recoveryRequest.reload()
  },
  { immediate: true },
)

watch(
  () => recoveryRequest.data,
  (data) => {
    if (data) recovery.value = data
  },
  { immediate: true },
)

const enabled = computed(() => Boolean(values.value.allow_guest_checkout))
const recoveryEnabled = computed(() => Boolean(recovery.value?.enabled))
const recoveryDelay = computed(() => String(recovery.value?.delay_hours ?? 10))
const recoveryAudience = computed(() => recovery.value?.audience ?? 'Email Subscribers')

//// Neoffice — the quotes (b2b/quote_settings.py): the stored words, and those the merchant reads.
const QUOTE_REQUESTERS = [
  { label: __('Everybody', null, 'Who may ask for a quote'), value: 'Everyone' },
  { label: __('Wholesale customers', null, 'Who may ask for a quote'), value: 'Wholesale Customers' },
  { label: __('Nobody', null, 'Who may ask for a quote'), value: 'Nobody' },
]
const QUOTE_ANSWERS = [
  { label: __('Within one working day'), value: 'One Working Day' },
  { label: __('Within two working days'), value: 'Two Working Days' },
  { label: __('Within a week'), value: 'One Week' },
  { label: __('No delay announced'), value: 'Not Announced' },
]
const requesters = computed(() => values.value.custom_quote_requests || 'Everyone')
const takesQuotes = computed(
  () => requesters.value === 'Everyone' || (requesters.value === 'Wholesale Customers' && b2bEnabled.value),
)

async function saveRequesters(value) {
  await commit('custom_quote_requests', value, __('Quote requests'))
  // The row « Quotes » joins the menu at once; closed again, it stays for the requests already received.
  if (takesQuotes.value) b2bQuotesEnabled.value = true
}

async function updateRecovery(patch, successMessage) {
  //// Neoffice — a reminder of somebody else is published in this account's name once they agree
  const question = (patch.enabled ?? recoveryEnabled.value) ? recovery.value?.ask_before_publishing : null
  if (!(await agreesToPublish(__('Abandoned checkout emails'), question))) return
  savingRecovery.value = true
  //// Neoffice — `take_over`: they agreed to the question above
  const updated = await abandonedCheckoutActions.call('save_recovery_settings', { ...patch, take_over: question ? 1 : 0 })
  savingRecovery.value = false
  if (!updated) return
  recovery.value = updated
  toast.success(successMessage)
}

function openEmailTemplate() {
  pendingCustomerEmail.value = 'abandoned_checkout'
  settingsDialog.tab = 'emails'
}

function openWorkflowEditor() {
  if (!recovery.value?.flow_name) return
  router.push({
    name: 'AutomationEditor',
    params: { id: recovery.value.flow_name },
    query: { from: 'checkout' },
  })
}
</script>

<template>
  <SettingsPanelHeader
    :title="__('Checkout flow') /* //// Neoffice — the name of this settings page, as the sidebar has it */"
    :description="__('How shoppers check out.') /* //// Neoffice — the returns have their own page */"
  />

  <SettingsBody v-scroll-fade>
    <!-- A refused read must not read as "guest checkout is off". -->
    <EmptyState
      v-if="settings.error"
      compact
      icon="lucide-triangle-alert"
      :title="__('Checkout settings could not be loaded')"
      :description="errorMessage(settings.error, __('Your saved checkout settings are still active. Try again.'))"
    >
      <Button :label="__('Try again')" variant="subtle" theme="gray" :loading="settings.loading" @click="settings.reload()" />
    </EmptyState>

    <SettingsSkeleton v-else-if="settings.loading && !settings.data" :rows="4" />

    <div v-else class="divide-y divide-outline-gray-1">
      <SettingsRow
        :title="__('Allow guest checkout')"
        :description="__('Off, and shoppers sign in with an emailed code before they pay. Past guest orders stay viewable.')"
      >
        <Switch
          size="sm"
          :model-value="enabled"
          :disabled="save.loading"
          @update:model-value="commit('allow_guest_checkout', $event ? 1 : 0, __('Guest checkout'))"
        />
      </SettingsRow>

      <SettingsRow
        v-if="enabled"
        :title="__('Order link shows full details for (days)')"
        :description="__('The emailed order link shows the address and payment for this long, then only status and tracking. 0 means always.')"
      >
        <TextInput
          :model-value="values.guest_order_link_days"
          class="w-full sm:w-40"
          type="number"
          min="0"
          :disabled="save.loading"
          @change="commit('guest_order_link_days', $event.target.value, __('Order link days'))"
        />
      </SettingsRow>

      <!-- //// Neoffice — upstream's « Return window (days) » field is not here: the returns have a page of their own (ReturnSettings.vue). -->

      <!-- //// Neoffice — the quotes: who asks, what the shop announces, how long an answer holds -->
      <div class="divide-y divide-outline-gray-1 pt-5">
        <h3 class="pb-2 text-base font-medium text-ink-gray-8">{{ __('Quotes') }}</h3>
        <SettingsRow
          :title="__('Ask for a quote from the cart')"
          :description="__('A second button under “Continue to checkout”. Prices on request and sold-out products lead there too.')"
        >
          <Select
            class="w-full sm:w-56 max-sm:h-10"
            :aria-label="__('Ask for a quote from the cart')"
            :model-value="requesters"
            :options="QUOTE_REQUESTERS"
            :disabled="save.loading"
            @update:model-value="saveRequesters"
          />
        </SettingsRow>
        <template v-if="takesQuotes">
          <SettingsRow
            :title="__('Announced answer')"
            :description="__('Written under the button and in the confirmation email.')"
          >
            <Select
              class="w-full sm:w-56 max-sm:h-10"
              :aria-label="__('Announced answer')"
              :model-value="values.custom_quote_answer || 'One Working Day'"
              :options="QUOTE_ANSWERS"
              :disabled="save.loading"
              @update:model-value="commit('custom_quote_answer', $event, __('Announced answer'))"
            />
          </SettingsRow>
          <SettingsRow
            :title="__('A quote holds')"
            :description="__('The date fills itself in. You change it quote by quote.')"
          >
            <TextInput
              :model-value="values.custom_quote_validity_days || 30"
              class="w-full sm:w-40"
              type="number"
              inputmode="numeric"
              min="1"
              max="365"
              :aria-label="__('How long a quote holds, in days')"
              :disabled="save.loading"
              @change="commit('custom_quote_validity_days', $event.target.value, __('How long a quote holds'))"
            >
              <template #suffix><span class="text-sm text-ink-gray-6">{{ __('days') }}</span></template>
            </TextInput>
          </SettingsRow>
        </template>
      </div>

      <!-- //// Neoffice — the recovery settings read Frappe 16's automation engine; a Frappe 15 site has none (canUseAutomations). -->
      <div v-if="recovery && canUseAutomations" class="divide-y divide-outline-gray-1 pt-5">
        <div class="pb-2">
          <div class="flex items-center gap-2">
            <h3 class="text-base font-medium text-ink-gray-8">{{ __('Abandoned checkout emails') }}</h3>
            <Badge
              v-if="recovery.is_customized"
              :label="__('Customized flow')"
              theme="gray"
              variant="subtle"
            />
          </div>
          <p class="mt-1 text-sm text-ink-gray-5">
            {{ __('Automatically email shoppers who leave checkout after entering their email address.') }}
          </p>
        </div>

        <div v-if="recovery.disabled_reason" class="py-3">
          <Alert
            theme="red"
            variant="subtle"
            :title="__('Recovery automation paused')"
            :description="recovery.disabled_reason"
          />
        </div>

        <SettingsRow
          :title="__('Send abandoned checkout emails')"
          :description="__('Powered by a Frappe Automation Flow that waits for an order before emailing the shopper.')"
        >
          <Switch
            size="sm"
            :model-value="recoveryEnabled"
            :disabled="savingRecovery"
            @update:model-value="
              updateRecovery(
                { enabled: $event },
                $event ? __('Abandoned checkout emails are on') : __('Abandoned checkout emails are off'),
              )
            "
          />
        </SettingsRow>

        <template v-if="recoveryEnabled && !recovery.is_customized">
          <SettingsRow
            :title="__('Send to')"
            :description="__('Choose whether to email only marketing subscribers or anyone who enters an email at checkout.')"
          >
            <Select
              class="w-full sm:w-56 max-sm:h-10"
              :model-value="recoveryAudience"
              :options="RECOVERY_AUDIENCE_OPTIONS"
              :disabled="savingRecovery"
              @update:model-value="updateRecovery({ audience: $event }, __('Recovery audience saved'))"
            />
          </SettingsRow>

          <SettingsRow
            :title="__('Send after')"
            :description="__('Wait this long after checkout is abandoned before sending the reminder.')"
          >
            <Select
              class="w-full sm:w-56 max-sm:h-10"
              :model-value="recoveryDelay"
              :options="RECOVERY_DELAY_OPTIONS"
              :disabled="savingRecovery"
              @update:model-value="updateRecovery({ delay_hours: Number($event) }, __('Recovery delay saved'))"
            />
          </SettingsRow>
        </template>

        <SettingsRow
          v-if="recovery.flow_name"
          :title="recovery.is_customized ? __('Custom workflow') : __('Workflow')"
          :description="
            recovery.is_customized
              ? __('Timing and audience are managed directly on the customized automation flow.')
              : __('Inspect steps, run a test, or add follow-up actions in the visual automation builder.')
          "
        >
          <Button
            icon-left="lucide-workflow"
            variant="subtle"
            theme="gray"
            :label="__('Edit workflow')"
            @click="openWorkflowEditor"
          />
        </SettingsRow>

        <SettingsRow
          :title="__('Email design')"
          :description="__('Preview the abandoned checkout email, send yourself a test, or pick a custom Email Template.')"
        >
          <Button
            variant="subtle"
            theme="gray"
            :label="__('Customize email')"
            @click="openEmailTemplate"
          />
        </SettingsRow>
      </div>

      <div v-else-if="recoveryRequest.error" class="pt-5">
        <EmptyState
          compact
          icon="lucide-triangle-alert"
          :title="__('Abandoned checkout email settings could not be loaded')"
          :description="errorMessage(recoveryRequest.error)"
        >
          <Button
            :label="__('Try again')"
            variant="subtle"
            theme="gray"
            :loading="recoveryRequest.loading"
            @click="recoveryRequest.reload()"
          />
        </EmptyState>
      </div>
    </div>
  </SettingsBody>
</template>
