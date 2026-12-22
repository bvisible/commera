<!-- //// Neoffice — added file (no upstream equivalent).
     « Configure » a payment method (design board 07d): offered at checkout or not, where and to whom, what it costs, its
     terms and minimum age, and beside it what the buyer sees. Every change is saved as it is made: nothing to lose on close.
     The gateway keys stay the system manager's, behind « Keys and connection » (upstream's own screen). -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Button, Select, Switch, TextInput } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import NeoRulesFields from './NeoRulesFields.vue'
import IntegrationConfig from '../settings/IntegrationConfig.vue'
import SettingsFieldControl from '../settings/SettingsFieldControl.vue'
import { methodRules, saveRules } from '../../data/methodRules'
import { __ } from '../../data/translation'

const ACCOUNT = 'on_account'

const props = defineProps({
  card: { type: Object, default: null },
  store: { type: Object, required: true },
  // The switch was flipped on a method that lacks its keys: the keys come first.
  turningOn: { type: Boolean, default: false },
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
    isKeysView.value = open.value && props.turningOn
  },
  { immediate: true },
)

async function save(changes) {
  state.value = 'saving'
  const data = await saveRules(props.card.slug, changes)
  state.value = data ? 'saved' : ''
}

// The fields of the modes that hold no secret (instructions, payment terms, ledger account) are the card's own.
const offlineFields = computed(() => {
  if (!props.card || props.card.read_only) return []
  return props.card.groups
    .flatMap((group) => group.fields)
    .filter((field) => !field.is_secret && !['custom_only_customer_group', 'only_customer_group'].includes(field.fieldname))
})
const hasKeys = computed(() => Boolean(props.card?.groups.some((group) => group.fields.some((field) => field.is_secret))))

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

// What a number box holds, sent only when it says something else than what is stored.
function saveNumber(key, raw) {
  const value = raw === '' ? 0 : Number(raw)
  if (Number.isNaN(value) || value === Number(rules.value[key])) return
  save({ [key]: value })
}

const NO_TERMS = 'none'
const termsOptions = computed(() => [
  { label: __('No terms of its own'), value: NO_TERMS },
  ...(rules.value?.options.terms ?? []).map((name) => ({ label: name, value: name })),
])

const groupsText = computed(() => rules.value?.customer_groups.join(', ') ?? '')
const shopsText = computed(() => rules.value?.shops.join(', ') ?? '')
const whoSees = computed(() => {
  if (!rules.value) return ''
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
      <label v-if="canEdit" class="neo-switch mb-4 flex items-center gap-3 text-base-medium">
        <Switch size="sm" :model-value="card.enabled" :disabled="store.loading.value" @update:model-value="emit('toggle', card, $event)" />
        {{ __('Offered at checkout') }}
      </label>
      <p v-else class="mb-4 flex flex-wrap items-center gap-2">
        <span class="neo-pill" :class="card.enabled ? 'neo-pill--success' : 'neo-pill--muted'">
          {{ card.enabled ? __('Offered at checkout') : __('Not offered') }}
        </span>
        <span class="neo-help">{{ __('Read only. Your administrator changes these.') }}</span>
      </p>

      <template v-if="rules">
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
          <label class="neo-help mb-1 block" :for="`fee-${card.slug}`">{{ __('In % of the amount') }}</label>
          <div class="flex flex-wrap items-center gap-3">
            <TextInput
              :id="`fee-${card.slug}`"
              class="w-40"
              type="number"
              :model-value="rules.fee_percent"
              @change="saveNumber('fee_percent', $event.target.value)"
            />
            <span class="neo-help min-w-0 flex-1">{{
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

        <p class="neo-eyebrow neo-section">{{ __('Minimum age') }}</p>
        <label class="neo-help mb-1 block" :for="`age-${card.slug}`">{{ __('To pay this way') }}</label>
        <div class="flex flex-wrap items-center gap-3">
          <TextInput
            :id="`age-${card.slug}`"
            class="w-40"
            type="number"
            :model-value="rules.minimum_age || ''"
            @change="saveNumber('minimum_age', $event.target.value)"
          />
          <span class="neo-help min-w-0 flex-1">{{ __('The buyer gives their date of birth. Empty: no check.') }}</span>
        </div>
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

      <p v-if="hasKeys && canEdit" class="neo-section">
        <Button ref="keysButton" variant="subtle" theme="gray" :label="__('Keys and connection')" @click="isKeysView = true" />
      </p>
    </template>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('What the buyer sees') }}</p>
      <div class="rounded-lg border border-outline-gray-2 bg-surface-base p-3">
        <p class="m-0 flex items-center gap-2 text-base-medium">
          <span class="size-4 shrink-0 rounded-full border-[5px] border-ink-gray-9" aria-hidden="true" />
          {{ card.label }}
        </p>
        <p v-if="rules?.fee_percent" class="neo-help mt-3 flex justify-between border-t border-outline-gray-1 pt-3">
          <span>{{ __('Payment fee {0}%', [rules.fee_percent]) }}</span>
        </p>
        <p v-if="rules?.terms" class="neo-link mt-3 border-t border-outline-gray-1 pt-3 text-sm-medium">
          {{ __('Read the terms') }}
        </p>
        <p v-if="rules?.minimum_age" class="neo-help mt-3 border-t border-outline-gray-1 pt-3">
          {{ __('Date of birth (from {0})', [rules.minimum_age]) }}
        </p>
      </div>
      <p v-if="whoSees" class="neo-note mt-3">{{ whoSees }}</p>
      <p v-if="state" class="mt-auto pt-3" aria-live="polite">
        <span class="neo-pill" :class="state === 'saved' ? 'neo-pill--success' : 'neo-pill--muted'">
          {{ state === 'saved' ? __('Saved') : __('Saving…') }}
        </span>
      </p>
    </template>
  </NeoDrawer>
</template>
