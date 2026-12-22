<!-- //// Neoffice — added file (no upstream equivalent).
     The customer's access to the partner API (design boards 08 and 10). Their key is made in their account, never shown here. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, Skeleton, dayjs, toast } from 'frappe-ui'
import PartnerAccessDrawer from './PartnerAccessDrawer.vue'
import { useAdminAction, useAdminRead } from '../../data/api'
import { b2bEnabled } from '../../data/boot'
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
const isShown = computed(() => b2bEnabled.value || Boolean(status.value))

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
  <section v-if="isShown" class="rounded-5 border border-outline-gray-1 p-4">
    <Skeleton v-if="request.loading && !access" class="h-24 w-full rounded-4" />
    <template v-else-if="access">
      <div class="flex items-center justify-between gap-3">
        <h2 class="text-lg-semibold text-ink-gray-8">{{ __('API access') }}</h2>
        <span class="neo-pill" :class="pill[0]">{{ pill[1]() }}</span>
      </div>

      <p v-if="settings.data && !settings.data.enabled" class="neo-note mt-3 flex-wrap items-center">
        <span class="min-w-0 flex-1">{{ __('The API address is closed for the whole shop: no key answers.') }}</span>
        <Button variant="outline" :label="__('Open it')" :loading="busy === 'open'" @click="openApi" />
      </p>

      <template v-if="!status || status === 'Refused'">
        <p class="mt-2 text-base text-ink-gray-7">{{ __('No software of this customer reads your catalogue.') }}</p>
        <div class="mt-3">
          <Button variant="outline" icon-left="lucide-key-round" :label="__('Give API access')" @click="isDrawerOpen = true" />
        </div>
      </template>

      <template v-else-if="status === 'Requested'">
        <p v-if="access.use_case" class="neo-note mt-3 whitespace-pre-line" dir="auto">{{ access.use_case }}</p>
        <p v-if="access.expected_volume" class="neo-help mt-2">{{ __('Expected volume: {0}', [access.expected_volume]) }}</p>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <Button variant="solid" theme="gray" :label="__('Give access…')" @click="isDrawerOpen = true" />
          <Button variant="ghost" :label="__('Refuse')" :loading="busy === 'refuse'" @click="refuse" />
        </div>
      </template>

      <template v-else>
        <div v-if="status === 'Active' && rights.length" class="mt-3 flex flex-wrap gap-2">
          <span v-for="right in rights" :key="right" class="neo-tag">{{ right }}</span>
        </div>
        <p v-if="status === 'Suspended'" class="mt-2 text-base text-ink-gray-7">
          {{ __('The calls of their key are refused since {0}.', [longDate(access.decided_on)]) }}
        </p>
        <dl class="mt-3 divide-y divide-outline-gray-1 border-t border-outline-gray-1 text-sm">
          <div class="flex justify-between gap-3 py-2">
            <dt class="text-ink-gray-6">{{ __('Key') }}</dt>
            <dd class="m-0 min-w-0 text-end">
              <span v-if="access.key_id" class="font-mono text-ink-gray-9">{{ access.key_id }}…</span>
              <span v-else class="text-ink-gray-7">{{ __('Not made yet') }}</span>
              <span v-if="access.key_created_on" class="block text-ink-gray-6">
                {{ __('made on {0}', [longDate(access.key_created_on)]) }}
              </span>
            </dd>
          </div>
          <div class="flex justify-between gap-3 py-2">
            <dt class="text-ink-gray-6">{{ __('Last call') }}</dt>
            <dd class="m-0 text-end text-ink-gray-9">
              {{ lastCall }}
              <span class="block text-ink-gray-6">{{ callsNote }}</span>
            </dd>
          </div>
          <div class="flex justify-between gap-3 py-2">
            <dt class="text-ink-gray-6">{{ __('Limits') }}</dt>
            <dd class="m-0 text-end tabular-nums text-ink-gray-9">
              {{ __('{0} / min · {1} / day', [count(access.calls_per_minute), count(access.calls_per_day)]) }}
            </dd>
          </div>
        </dl>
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
