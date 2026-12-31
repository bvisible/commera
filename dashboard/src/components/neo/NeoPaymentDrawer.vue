<!-- //// Neoffice — added file (no upstream equivalent).
     « Configure » a payment method (design board 07d): the name the buyer reads, offered at checkout or not, where and to whom, what it costs, its
     terms and minimum age, and beside it what the buyer sees. Every change is saved as it is made: nothing to lose on close.
     The gateway keys stay the system manager's, behind « Keys and connection » (upstream's own screen). -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Button, Select, Switch, TextInput } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import NeoRulesFields from './NeoRulesFields.vue'
import IntegrationConfig from '../settings/IntegrationConfig.vue'
import SettingsFieldControl from '../settings/SettingsFieldControl.vue'
import { b2bEnabled } from '../../data/boot'
import { erpnextLink } from '../../data/erpnext'
import { fullMoney } from '../../data/format'
import { methodRules, saveRules } from '../../data/methodRules'
import { pickupLocations } from '../../data/pickupLocations'
import { __ } from '../../data/translation'
import { settings } from '../../ia/settings'
import { getBuyerName, hasKeys, isOffered, lacksPickupPlace, listOwnFields, PICKUP } from '../../utils/neoPaymentState'

const ACCOUNT = 'on_account'

const props = defineProps({
  card: { type: Object, default: null },
  store: { type: Object, required: true },
  // The switch was flipped on a method that lacks its keys: the keys come first.
  turningOn: { type: Boolean, default: false },
  // Another method offered to the same buyers reads the same.
  hasTwin: { type: Boolean, default: false },
})

const emit = defineEmits(['toggle'])
const open = defineModel('open', { type: Boolean, required: true })

const rules = computed(() => (props.card ? methodRules[props.card.slug] : null))
const isAccount = computed(() => props.card?.slug === ACCOUNT)
const canEdit = computed(() => Boolean(props.card) && !props.card.read_only)
const isKeysView = ref(false)
const state = ref('')

watch(
  () => [open.value, props.card?.slug],
  () => {
    state.value = ''
    isKeysView.value = open.value && props.turningOn && !props.card?.connection
  },
  { immediate: true },
)

async function save(changes) {
  state.value = 'saving'
  const data = await saveRules(props.card.slug, changes)
  state.value = data ? 'saved' : ''
}

const offlineFields = computed(() => (props.card ? listOwnFields(props.card) : []))
const withKeys = computed(() => Boolean(props.card && hasKeys(props.card)))

async function saveField(field, value) {
  state.value = 'saving'
  const saved = await props.store.save(props.card.slug, props.card.enabled, { [field.fieldname]: value })
  state.value = saved ? 'saved' : ''
}

async function saveKeys(values) {
  const enabled = props.turningOn || props.card.enabled
  const saved = await props.store.save(props.card.slug, enabled, values)
  if (saved) isKeysView.value = false
}

const NAME_LENGTH = 60 // method_display.py
const buyerName = computed(() => (props.card ? getBuyerName(props.card, rules.value) : ''))
function saveName(raw) {
  const name = raw.trim()
  if (name !== rules.value.name) save({ name })
}

// What a number box holds, sent only when it says something else than what is stored.
function saveNumber(key, raw) {
  const value = raw === '' ? 0 : Number(raw)
  if (Number.isNaN(value) || value === Number(rules.value[key])) return
  save({ [key]: value })
}

// What the fee comes to on an order of this amount, for the picture of the checkout.
const SAMPLE_ORDER = 200

const NO_TERMS = 'none'
const termsOptions = computed(() => [
  { label: __('No terms of its own'), value: NO_TERMS },
  ...(rules.value?.options.terms ?? []).map((name) => ({ label: name, value: name })),
])

const groupsText = computed(() => rules.value?.customer_groups.join(', ') ?? '')
const shopsText = computed(() => rules.value?.shops.join(', ') ?? '')
const lacksPlace = computed(() => Boolean(props.card) && lacksPickupPlace(props.card, pickupLocations.placeCount.value))
const whoSees = computed(() => {
  if (!rules.value) return ''
  if (props.card.slug === PICKUP) return __('Only a buyer who collects the order in store sees it.')
  const shops = rules.value.shops.length ? __('in {0}', [shopsText.value]) : __('in every shop')
  if (isAccount.value) {
    return rules.value.customer_groups.length
      ? __('Only a signed-in customer of {0} sees it, {1}. Never the public.', [groupsText.value, shops])
      : __('Only a signed-in reseller sees it, {0}. Never the public.', [shops])
  }
  return rules.value.customer_groups.length
    ? __('Only a signed-in customer of {0} sees it, {1}.', [groupsText.value, shops])
    : __('Every buyer sees it, {0}.', [shops])
})

function openTab(tab) {
  open.value = false
  settings.tab = tab
}

// In this tab: a page left open behind would still say the account is not connected.
const openConnection = () => window.location.assign(props.card.connection.url)

// Back from the keys, the focus returns to the button that led there.
const keysButton = ref(null)
async function leaveKeys() {
  isKeysView.value = false
  await nextTick()
  keysButton.value?.$el?.focus()
}
</script>

<template>
  <NeoDrawer v-if="card" v-model:open="open" :eyebrow="__('Configure')" :title="card.label">
    <template #title-extra>
      <span v-if="isAccount" class="neo-pill neo-pill--ink">{{ __('B2B only') }}</span>
    </template>

    <!-- neo-settings-page: the window's own side gutters replace the old dialog's. -->
    <div v-if="isKeysView" class="neo-settings-page">
      <IntegrationConfig
        :card="card"
        :turning-on="turningOn"
        :saving="store.loading.value"
        :test-connection="store.testConnection"
        @back="leaveKeys"
        @save="saveKeys"
      />
    </div>

    <template v-else>
      <label v-if="canEdit" class="mb-4 flex items-center gap-3 text-base-medium">
        <Switch size="sm" :model-value="isOffered(card)" :disabled="store.loading.value" @update:model-value="emit('toggle', card, $event)" />
        {{ __('Offered at checkout') }}
      </label>
      <p v-else class="mb-4 flex flex-wrap items-center gap-2">
        <span class="neo-pill" :class="isOffered(card) ? 'neo-pill--success' : 'neo-pill--muted'">
          {{ isOffered(card) ? __('Offered at checkout') : __('Not offered') }}
        </span>
        <span class="neo-help">{{ __('Your administrator switches it on and off. The rest is yours to change.') }}</span>
      </p>

      <!-- An account connected in Neoffice: its keys are typed there, once, and never asked here. -->
      <div v-if="card.connection" class="mb-5">
        <p class="neo-eyebrow neo-section">{{ __('{0} account', [card.label]) }}</p>
        <p class="m-0 flex flex-wrap items-center gap-2">
          <span class="neo-pill" :class="card.connection.is_connected ? 'neo-pill--success' : 'neo-pill--muted'">
            {{ card.connection.is_connected ? __('Connected in Neoffice') : __('Not connected in Neoffice yet') }}
          </span>
          <span v-if="card.connection.is_connected && card.test_mode" class="neo-pill neo-pill--warn">{{ __('Test mode: no real payment') }}</span>
        </p>
        <p class="neo-help mb-3 mt-2">
          {{ __('The keys are typed once, in Neoffice. The shop uses the same account.') }}
          <template v-if="!card.connection.url">{{ __('Your administrator changes them there.') }}</template>
        </p>
        <Button
          v-if="card.connection.url"
          :variant="card.connection.is_connected ? 'outline' : 'solid'"
          theme="gray"
          :label="card.connection.is_connected ? __('Manage the connection') : __('Connect {0}', [card.label])"
          @click="openConnection"
        />
      </div>

      <template v-if="rules">
        <div class="mb-5">
          <label class="neo-eyebrow neo-section block" :for="`name-${card.slug}`">{{ __('Name the buyer reads') }}</label>
          <TextInput
            :id="`name-${card.slug}`"
            class="w-full"
            type="text"
            :maxlength="NAME_LENGTH"
            :placeholder="rules.first_name"
            :model-value="rules.name"
            @change="saveName($event.target.value)"
          />
          <p class="neo-help mb-0 mt-1.5">{{ __('At the checkout, on the order, in the e-mails and on the invoice. Empty: « {0} ».', [rules.first_name]) }}</p>
          <p v-if="hasTwin" class="neo-note mt-3">{{ __('Another method has the same name: the buyer cannot tell them apart') }}</p>
        </div>

        <NeoRulesFields :options="rules.options" :shops="rules.shops" :groups="rules.customer_groups" @change="save" />
        <p class="neo-help mt-3">
          <template v-if="isAccount">
            <strong>{{ __('Never offered to the public, even when nothing is ticked.') }}</strong>
            {{ __('Nothing ticked: every shop; for the groups, the resellers.') }}
          </template>
          <template v-else>{{ __('Nothing ticked: everywhere, for everyone.') }}</template>
        </p>

        <template v-if="rules.surcharge_available">
          <p class="neo-eyebrow neo-section">{{ __('Payment fee') }}</p>
          <div class="neo-aside">
            <div class="min-w-0">
              <label class="neo-help mb-1 block" :for="`fee-${card.slug}`">{{ __('In % of the amount') }}</label>
              <TextInput
                :id="`fee-${card.slug}`"
                class="w-full"
                type="number"
                step="0.1"
                min="0"
                :model-value="rules.fee_percent.toFixed(1)"
                @change="saveNumber('fee_percent', $event.target.value)"
              >
                <template #suffix><span aria-hidden="true">%</span></template>
              </TextInput>
            </div>
            <span class="neo-help min-w-0">{{
              __('Shown to the buyer before ordering. PayPal forbids charging more fees than for the other methods.')
            }}</span>
          </div>
        </template>

        <p class="neo-eyebrow neo-section">{{ __('Terms of this method') }}</p>
        <label class="neo-help mb-1 block">{{ __('Text shown to the buyer') }}</label>
        <Select
          class="w-full"
          :options="termsOptions"
          :model-value="rules.terms || NO_TERMS"
          @update:model-value="save({ terms: $event === NO_TERMS ? '' : $event })"
        />
        <p v-if="rules.terms" class="mb-0 mt-1.5 flex flex-wrap justify-between gap-x-3">
          <span class="neo-help">{{ __('A button opens it under the chosen method.') }}</span>
          <a
            v-if="rules.options.can_edit_terms"
            class="neo-textlink !text-[12.5px]"
            :href="erpnextLink('Terms and Conditions', rules.terms)"
            target="_blank"
            rel="noopener"
          >
            {{ __('Change the text') }} →
          </a>
        </p>

        <p class="neo-eyebrow neo-section">{{ __('Minimum age') }}</p>
        <div class="neo-aside">
          <div class="min-w-0">
            <label class="neo-help mb-1 block" :for="`age-${card.slug}`">{{ __('To pay this way') }}</label>
            <TextInput
              :id="`age-${card.slug}`"
              class="w-full"
              type="number"
              min="0"
              :model-value="rules.minimum_age || ''"
              @change="saveNumber('minimum_age', $event.target.value)"
            >
              <template #suffix><span aria-hidden="true">{{ __('years', null, 'Age') }}</span></template>
            </TextInput>
          </div>
          <span class="neo-help min-w-0">{{ __('The buyer gives their date of birth. Empty: no check.') }}</span>
        </div>

        <template v-if="isAccount && b2bEnabled">
          <p class="neo-eyebrow neo-section">{{ __('Set on the group') }}</p>
          <p class="neo-row m-0 flex-wrap gap-x-1.5">
            {{ __('The time to pay and the first order.') }}
            <button type="button" class="neo-textlink" @click="openTab('wholesale')">{{ __('Open Wholesale') }} →</button>
          </p>
        </template>
      </template>

      <template v-if="offlineFields.length">
        <p class="neo-eyebrow neo-section">{{ __('Other settings') }}</p>
        <div v-for="field in offlineFields" :key="field.fieldname" class="mb-3">
          <label class="neo-help mb-1 block">{{ __(field.label) }}</label>
          <SettingsFieldControl
            :field="field"
            :model-value="field.value"
            link-options-path="integrations.get_link_options"
            class="w-full"
            @change="saveField(field, $event)"
          />
        </div>
      </template>

      <p v-if="withKeys && canEdit" class="neo-section">
        <Button ref="keysButton" variant="subtle" theme="gray" :label="__('Keys and connection')" @click="isKeysView = true" />
      </p>
    </template>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('What the buyer sees') }}</p>
      <!-- A picture of the checkout, not a form: nothing in it is a control. -->
      <div class="neo-preview">
        <p class="m-0 flex items-center gap-2.5 font-bold">
          <span class="neo-preview__radio" aria-hidden="true" />
          {{ buyerName }}
        </p>
        <p v-if="rules?.fee_percent" class="neo-preview__line mb-0" :title="__('For an order of {0}', [fullMoney(SAMPLE_ORDER)])">
          <span class="text-ink-gray-5">{{ __('Payment fee {0}%', [rules.fee_percent]) }}</span>
          <strong class="tabular-nums">{{ fullMoney((SAMPLE_ORDER * rules.fee_percent) / 100) }}</strong>
        </p>
        <p v-if="rules?.terms" class="neo-preview__line neo-link mb-0 font-semibold">{{ __('Read the terms') }} →</p>
        <div v-if="rules?.minimum_age" class="neo-preview__line !block">
          <p class="neo-label m-0 mb-1">{{ __('Date of birth (from {0})', [rules.minimum_age]) }}</p>
          <p class="neo-preview__field m-0">{{ __('dd.mm.yyyy') }}</p>
        </div>
      </div>
      <p v-if="whoSees" class="neo-note mt-3">{{ whoSees }}</p>
      <p v-if="lacksPlace" class="neo-note mt-3 flex-wrap">
        <span>{{ __('No pickup location yet: nobody sees it') }}</span>
        <button type="button" class="neo-textlink" @click="openTab('pickup')">{{ __('Pickup locations') }} →</button>
      </p>
      <p v-if="state" class="mt-auto pt-3" aria-live="polite">
        <span class="neo-pill" :class="state === 'saved' ? 'neo-pill--success' : 'neo-pill--muted'">
          {{ state === 'saved' ? __('Saved') : __('Saving…') }}
        </span>
      </p>
    </template>
  </NeoDrawer>
</template>
