<!-- //// Neoffice — added file (no upstream equivalent).
     The customer's access to the partner API (design boards 08 and 10). Their key is made in their account, never shown here. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, Skeleton, dayjs, toast } from 'frappe-ui'
import PartnerAccessDrawer from './PartnerAccessDrawer.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { b2bEnabled } from '../../data/boot'
import { errorMessage } from '../../data/errors'
import { count, longDate } from '../../data/format'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const props = defineProps({
  customerId: { type: String, required: true },
  customerName: { type: String, required: true },
})

const request = useAdminRead('partner_api.get_partner_access', {
  params: () => ({ customer: props.customerId }),
  refetch: true,
  quiet: true,
})
const settings = useAdminRead('partner_api.get_partner_api_settings', { quiet: true })

const access = computed(() => request.data)
const status = computed(() => access.value?.status ?? '')
const isDrawerOpen = ref(false)
// Shown with wholesale on, and always for a customer who already has an access or asked for one.
const isShown = computed(() => (b2bEnabled.value || Boolean(status.value)) && request.error?.type !== 'PermissionError')

const STATES = {
  '': ['neo-pill--muted', () => __('No access')],
  Requested: ['neo-pill--warn', () => __('Request received')],
  Active: ['neo-pill--success', () => __('Active', null, 'API access')],
  Suspended: ['neo-pill--danger', () => __('Suspended', null, 'API access')],
  Refused: ['neo-pill--muted', () => __('Refused', null, 'API access')],
}
const pill = computed(() => STATES[status.value] ?? STATES[''])

const rights = computed(() =>
  [
    ['scope_catalogue', __('Catalogue')],
    ['scope_prices', __('Prices')],
    ['scope_stock', __('Stock')],
    ['scope_orders', __('Their orders')],
    ['scope_send_orders', __('Send orders')],
  ]
    .filter(([key]) => access.value?.[key])
    .map(([, label]) => label),
)

const lastCall = computed(() => (access.value?.last_used_on ? dayjs(access.value.last_used_on).fromNow() : __('None yet')))
const callsNote = computed(() =>
  [
    __('{0} today', [count(access.value?.calls_today ?? 0)]),
    access.value?.refused_last_7_days ? __('{0} refused over 7 days', [count(access.value.refused_last_7_days)]) : '',
  ]
    .filter(Boolean)
    .join(' · '),
)

const actions = {
  refuse: useAdminAction('partner_api.refuse_partner_access'),
  suspend: useAdminAction('partner_api.suspend_partner_access'),
  resume: useAdminAction('partner_api.resume_partner_access'),
  revoke: useAdminAction('partner_api.revoke_partner_key'),
  open: useAdminAction('partner_api.save_partner_api_settings'),
}
const busy = ref('')

async function run(key, params, done, question) {
  if (question && !(await askConfirm({ ...question, cancelLabel: __('Cancel') }))) return
  busy.value = key
  try {
    if (await actions[key].submit(params)) {
      await Promise.all([request.reload(), settings.reload()])
      toast.success(done)
    }
  } catch {
    // useAdminAction has already said why.
  } finally {
    busy.value = ''
  }
}

const customer = () => ({ customer: props.customerId })
const refuse = () =>
  run('refuse', customer(), __('Request refused'), {
    title: __('Refuse this request?'),
    message: __('{0} gets no access. You can still give one later.', [props.customerName]),
    confirmLabel: __('Refuse'),
  })
const suspend = () =>
  run('suspend', customer(), __('Access suspended'), {
    title: __('Suspend this access?'),
    message: __('The calls of their key are refused at once. Their account, orders and invoices stay as they are.'),
    confirmLabel: __('Suspend'),
  })
const resume = () => run('resume', customer(), __('Access resumed'))
const revoke = () =>
  run('revoke', customer(), __('Key revoked'), {
    title: __('Revoke this key?'),
    message: __('It stops for good and cannot be restored. They make a new one in their account.'),
    confirmLabel: __('Revoke the key'),
  })
const openApi = () => run('open', { enabled: 1 }, __('The API address is open'))

async function saved() {
  await request.reload()
}
</script>

<template>
  <section v-if="isShown" class="neo-card neo-card--accent" :aria-label="__('API access')">
    <div class="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
      <h2 class="neo-card__title !m-0">{{ __('API access') }}</h2>
      <span v-if="access" class="neo-pill" :class="pill[0]">{{ pill[1]() }}</span>
    </div>

    <p v-if="request.error && !access" class="neo-note m-0">
      <span class="min-w-0 flex-1">{{ errorMessage(request.error) }}</span>
      <Button variant="ghost" :label="__('Try again')" @click="request.reload()" />
    </p>
    <div v-else-if="!access" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 3" :key="row" class="h-6 w-full rounded-4" />
    </div>

    <template v-else>
      <p v-if="settings.data && !settings.data.enabled" class="neo-note m-0 mb-3 flex-wrap items-center">
        <span class="min-w-0 flex-1">{{ __('The API address is closed for the whole shop: no key answers.') }}</span>
        <Button variant="outline" :label="__('Open it')" :loading="busy === 'open'" @click="openApi" />
      </p>

      <template v-if="!status || status === 'Refused'">
        <p class="m-0 text-base">{{ __('No software of this customer reads your catalogue.') }}</p>
        <div class="mt-3">
          <Button variant="outline" icon-left="lucide-key-round" :label="__('Give API access')" @click="isDrawerOpen = true" />
        </div>
      </template>

      <template v-else-if="status === 'Requested'">
        <p v-if="access.use_case" class="neo-note m-0 whitespace-pre-line break-words" dir="auto">{{ access.use_case }}</p>
        <p v-if="access.expected_volume" class="neo-help mb-0 mt-2">{{ __('Expected volume: {0}', [access.expected_volume]) }}</p>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <Button variant="solid" theme="gray" :label="__('Give access…')" @click="isDrawerOpen = true" />
          <Button variant="ghost" :label="__('Refuse')" :loading="busy === 'refuse'" @click="refuse" />
        </div>
      </template>

      <template v-else>
        <div v-if="status === 'Active' && rights.length" class="mb-2 flex flex-wrap gap-1.5">
          <span v-for="right in rights" :key="right" class="neo-tag">{{ right }}</span>
        </div>
        <p v-if="status === 'Suspended'" class="m-0 mb-2 text-base">
          {{ __('The calls of their key are refused since {0}.', [longDate(access.decided_on)]) }}
        </p>
        <dl class="neo-facts">
          <div v-if="access.shop" class="neo-facts__row">
            <dt>{{ __('Prices of the shop') }}</dt>
            <dd><strong>{{ access.shop }}</strong></dd>
          </div>
          <div class="neo-facts__row">
            <dt>{{ __('Key') }}</dt>
            <dd>
              <strong v-if="access.key_id" class="font-mono">{{ access.key_id }}…</strong>
              <strong v-else>{{ __('None: they make it in their account.') }}</strong>
              <span v-if="access.key_created_on">{{ __('made on {0}', [longDate(access.key_created_on)]) }}</span>
            </dd>
          </div>
          <div class="neo-facts__row">
            <dt>{{ __('Last call') }}</dt>
            <dd><strong>{{ lastCall }}</strong><span>{{ callsNote }}</span></dd>
          </div>
          <div class="neo-facts__row">
            <dt>{{ __('Limits') }}</dt>
            <dd><strong>{{ __('{0} / min · {1} / day', [count(access.calls_per_minute), count(access.calls_per_day)]) }}</strong></dd>
          </div>
        </dl>
        <p v-if="access.scope_stock && access.stock_warehouses_barred?.length" class="neo-help mb-0 mt-2 !text-ink-amber-7">
          {{ __('No longer counted in their stock: {0}.', [access.stock_warehouses_barred.join(', ')]) }}
        </p>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <template v-if="status === 'Active'">
            <Button variant="outline" :label="__('Change access')" @click="isDrawerOpen = true" />
            <Button variant="outline" :label="__('Suspend')" :loading="busy === 'suspend'" @click="suspend" />
          </template>
          <Button v-else variant="outline" :label="__('Resume', null, 'API access')" :loading="busy === 'resume'" @click="resume" />
          <Button v-if="access.key_id" variant="ghost" theme="red" :label="__('Revoke the key')" :loading="busy === 'revoke'" @click="revoke" />
        </div>
      </template>

      <PartnerAccessDrawer
        v-if="isDrawerOpen"
        v-model:open="isDrawerOpen"
        :customer-id="customerId"
        :customer-name="customerName"
        :access="access"
        @saved="saved"
      />
    </template>
  </section>
</template>
