<!-- //// Neoffice — added file (no upstream equivalent).
     A business account asked for, read and answered (boards d-visiteur, d-double, d-client, d-accepte). `request` is its key,
     « visitor:… » or « customer:… »; empty, the window is closed. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useClipboard } from '@vueuse/core'
import { Button, Select, Skeleton, TextInput, toast } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import RefuseRequestDialog from './RefuseRequestDialog.vue'
import { originOf, reasonsText, receivedText, termsText } from './accountRequest'
import { useAdminAction, useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count, fullMoney, longDate, shortDate } from '../../data/format'
import { __ } from '../../data/translation'
import { customerRoute } from '../../ia/routes'

const ANOTHER = 'another'

const emit = defineEmits(['answered'])
const key = defineModel('request', { type: String, default: '' })
const open = computed({ get: () => Boolean(key.value), set: (value) => value || (key.value = '') })

const read = useAdminRead('account_requests.get_account_request', { params: () => ({ request: key.value }), immediate: false, quiet: true })
const detail = ref(null)
// What the server did with the merchant's answer: the account it made, whether its e-mail left.
const done = ref(null)
const group = ref('')
// The customer the merchant says it is, or another company. Never chosen for them: a name and a VAT number are public, and
// the account opened reads that customer's orders.
const same = ref('')
const typed = reactive({ company: '', tax_id: '' })
const isRefusing = ref(false)

function show(data) {
  // An answer reads the request again for who gave it: they may answer.
  detail.value = { can_answer: true, ...data }
  // A colleague answered while the question was asked: nothing is left to refuse.
  if (data.state !== 'waiting') isRefusing.value = false
  group.value = data.group ?? ''
  same.value = ''
  Object.assign(typed, { company: data.company, tax_id: data.tax_id ?? '' })
}
watch(key, (value) => {
  isRefusing.value = false
  if (!value) return
  detail.value = done.value = null
  read.reload()
}, { immediate: true })
watch(() => read.data, (data) => data?.key === key.value && show(data))

const isVisitor = computed(() => detail.value.origin !== 'customer')
const isWaiting = computed(() => detail.value.state === 'waiting')
const isAccepted = computed(() => detail.value.state === 'accepted')
const alike = computed(() => (isAccepted.value ? [] : detail.value.look_alikes))
const known = computed(() => alike.value.find((row) => row.customer === same.value))
const chosen = computed(() => detail.value.groups.find((row) => row.group === group.value))
const sameEmail = computed(() => alike.value.some((row) => row.reasons.includes('email')))

const PILLS = {
  waiting: ['warn', __('To answer', null, 'A business account request')],
  accepted: ['success', __('Accepted', null, 'A business account request')],
  refused: ['muted', __('Refused', null, 'A business account request')],
}
const pill = computed(() => PILLS[detail.value.state] ?? ['muted', ''])

const who = computed(() => {
  const { company, contact, tax_id: tax, email, website, phone, since, orders, spent, pays } = detail.value
  const bought = orders && (spent == null ? count(orders) : `${count(orders)}, ${fullMoney(spent)}`)
  return [
    [detail.value.individual ? __('Name') : __('Company', null, 'A business account request'), company],
    [__('Contact'), contact],
    isVisitor.value ? [__('VAT number'), tax] : [__('Customer since'), since && longDate(since)],
    [__('Email'), email],
    [__('Website'), website],
    [__('Phone'), phone],
    ...(isVisitor.value ? [] : [[__('Orders'), bought || (orders === 0 && __('none yet', null, 'Orders of a customer'))], [__('Prices they pay'), pays ?? __("the public's", null, 'Prices they pay')]]),
  ].filter(([, value]) => value)
})
const places = computed(() => {
  const { billing = [], deliveries = [] } = detail.value
  if (!billing.length && !deliveries.length) return []
  const sent = deliveries.map((row) => [row.name || __('Delivery'), row.lines])
  return [[__('Billing'), billing], ...(sent.length ? sent : [[__('Delivery'), [__('the same', null, 'Delivery address')]]])]
})
const people = computed(() => detail.value.people ?? [])
// The sections there is something to say in, numbered as they come.
const sections = computed(() => {
  const names = ['who', places.value.length && 'places', people.value.length && 'people', detail.value.message && 'message', !isAccepted.value && 'group']
  return Object.fromEntries(names.filter(Boolean).map((name, index) => [name, index + 1]))
})

function alikeText(row) {
  const orders = row.orders === 1 ? __('1 order, on {0}', [shortDate(row.last_order)]) : row.orders && __('{0} orders, the last one on {1}', [count(row.orders), shortDate(row.last_order)])
  return [reasonsText(row.reasons), row.group, orders, row.disabled && __('switched off', null, 'A customer')].filter(Boolean).join(' · ')
}

const about = computed(() => {
  const { state, answered, answered_by: by, origin, shop, received, language } = detail.value
  const said = state === 'accepted' ? __('Accepted on') : __('Refused on')
  return [
    state !== 'waiting' && answered && [said, receivedText(answered)],
    state !== 'waiting' && by && [__('By', null, 'Who answered a request'), by],
    [__('Comes from'), originOf(origin)],
    [__('Shop'), shop],
    [__('Received', null, 'A business account request'), receivedText(received)],
    [__('Language'), language],
  ].filter((row) => row && row[1])
})

const firstName = computed(() => detail.value.contact || detail.value.company)
const answer = computed(() => {
  if (alike.value.length && !same.value) {
    return { label: __('Accept', null, 'A business account request'), note: __('Say first whether it is the same customer.'), ready: false }
  }
  if (alike.value.length && !known.value) {
    return { label: __('Accept', null, 'A business account request'), note: __('Correct the name or the VAT number first.'), ready: false }
  }
  if (known.value) {
    return {
      label: __('Open the account on their record'),
      note: known.value.kept_out ? __('Change their group on their page first.') : __('No customer is created. {0} gets the e-mail to choose a password.', [firstName.value]),
      ready: !known.value.kept_out,
    }
  }
  // A visitor's account opens all the same, and the window says what is left to do: a customer's has nothing else to give.
  if (!isVisitor.value && !detail.value.has_list && chosen.value && !chosen.value.price_list) {
    return {
      label: __('Accept', null, 'A business account request'),
      note: __('{0} has no price list yet. Give it one in Settings › Wholesale, or choose another group.', [chosen.value.group]),
      ready: false,
    }
  }
  const note = isVisitor.value
    ? __('Accepting creates the customer and their account, and sends them the e-mail to choose a password.')
    : __('Their account exists already. Accepting gives them the prices of their group and tells them by e-mail.')
  return { label: __('Accept', null, 'A business account request'), note: chosen.value ? note : __('Choose their group first.'), ready: Boolean(chosen.value) }
})

const accept = useAdminAction('account_requests.accept_account_request', { errorDuration: 12000 })
const refuse = useAdminAction('account_requests.refuse_account_request', { errorDuration: 12000 })
const correct = useAdminAction('account_requests.correct_account_request', { errorDuration: 12000 })
const isBusy = computed(() => accept.loading || refuse.loading || correct.loading)

async function send(action, params) {
  const asked = key.value
  try {
    // The state read here goes with the answer: one given on what a colleague has just changed is refused, and said.
    const said = await action.submit({ request: asked, shown: detail.value.state, ...params })
    if (said && key.value === asked) return said
    // The browser went back while it was sent: nothing else would say it.
    if (said?.told === false) toast.error(__('The e-mail to {0} did not leave.', [said.request.email]))
  } catch {
    // useAdminAction has already said why. A colleague may have answered: show the request as it is now.
    if (action !== correct && key.value === asked) read.reload()
  }
}
async function acceptIt() {
  const said = await send(accept, known.value ? { customer: known.value.customer } : { customer_group: group.value })
  if (said) close(said)
  emit('answered')
}
async function refuseIt(params) {
  const said = await send(refuse, params)
  if (said) {
    isRefusing.value = false
    close(said)
  }
  emit('answered')
}
function close(said) {
  done.value = said
  show(said.request)
}
async function correctIt() {
  const said = await send(correct, { company: typed.company, tax_id: typed.tax_id })
  if (!said) return
  show(said)
  if (said.look_alikes.length) same.value = ANOTHER
  emit('answered')
}

const { copy } = useClipboard({ legacy: true })
async function copyLink() {
  await copy(done.value.activation_link)
  toast.success(__('Link copied'))
}

// What is left to do about their prices, by what the server says it did.
const PRICES = {
  unpriced: [__('No wholesale price applies to them yet'), __('Give their group a price list, or choose one on their page.')],
  failed: [__('Wholesale access was not given'), __('Something went wrong. Give it on their page.')],
  kept: [__('Their prices stay the same'), __('To give them wholesale access, open their page.')],
}
const made = computed(() => {
  const { created, prices, told } = done.value
  const { customer, group: given, origin } = detail.value
  const row = created ? __('Customer created', null, 'A business account request') : origin === 'customer' ? __('They buy at the prices of their group') : __('Account opened on their record')
  return {
    row,
    meta: [customer, given && __('group {0}', [given])].filter(Boolean).join(' · '),
    prices: PRICES[prices],
    told,
  }
})
const left = computed(() => (done.value.waiting === 1 ? __('1 request left to answer.') : __('{0} requests left to answer.', [count(done.value.waiting)])))
</script>

<template>
  <NeoDrawer v-model:open="open" :before-close="() => !isBusy" :eyebrow="__('Business account request')" :title="detail?.company ?? ''">
    <template v-if="detail" #title-extra>
      <span class="neo-pill" :class="`neo-pill--${pill[0]}`">{{ pill[1] }}</span>
    </template>

    <p v-if="read.error && !detail" class="neo-note">
      <span class="min-w-0 flex-1">{{ errorMessage(read.error) }}</span>
      <Button :label="__('Try again')" variant="ghost" @click="read.reload()" />
    </p>
    <div v-else-if="!detail" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 4" :key="row" class="h-14 w-full rounded-lg" />
    </div>

    <template v-else>
      <section v-if="done && isAccepted" class="neo-card mb-5" aria-live="polite">
        <h3 class="neo-card__title">{{ __('The account is open') }}</h3>
        <div class="neo-row">
          <span class="lucide-check size-4 shrink-0 text-ink-green-7" aria-hidden="true" />
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block">{{ made.row }}</span>
            <span class="neo-line__meta block break-words">{{ made.meta }}</span>
          </span>
          <RouterLink class="neo-textlink" :to="customerRoute(detail.customer)">{{ __('Their page') }} →</RouterLink>
        </div>
        <div class="neo-row">
          <span class="size-4 shrink-0" :class="made.told ? 'lucide-check text-ink-green-7' : 'lucide-triangle-alert text-ink-amber-7'" aria-hidden="true" />
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block break-words">{{ made.told ? __('E-mail on its way to {0}', [detail.email]) : __('The e-mail did not leave') }}</span>
            <span v-if="done.activation_link" class="neo-line__meta block">
              {{ made.told ? __('With the link to choose a password. If nothing reaches them, send it to them yourself.') : __('Send them the link to choose a password yourself.') }}
            </span>
          </span>
          <button v-if="done.activation_link" type="button" class="neo-textlink" @click="copyLink">{{ __('Copy the link') }}</button>
        </div>
        <div v-if="made.prices" class="neo-row">
          <span class="lucide-triangle-alert size-4 shrink-0 text-ink-amber-7" aria-hidden="true" />
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block">{{ made.prices[0] }}</span>
            <span class="neo-line__meta block">{{ made.prices[1] }}</span>
          </span>
        </div>
      </section>

      <p v-else-if="detail.state === 'refused'" class="neo-note m-0 mb-5" aria-live="polite">
        <span>
          <strong v-if="detail.reason" class="block break-words">{{ detail.reason }}</strong>
          <template v-if="done?.told">{{ __('E-mail on its way to {0}', [detail.email]) }}</template>
          <template v-else-if="done && done.told === false">{{ __('The e-mail did not leave: {0} knows nothing of it yet.', [firstName]) }}</template>
          <template v-else>{{ __('You can still accept it.') }}</template>
        </span>
      </p>

      <section v-if="alike.length" class="neo-card neo-card--warn mb-5">
        <h3 class="neo-card__title">{{ alike.length === 1 ? __('One of your customers looks like them') : __('{0} of your customers look like them', [count(alike.length)]) }}</h3>
        <div v-for="row in alike" :key="row.customer" class="neo-row">
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block break-words">{{ row.name }}</span>
            <span class="neo-line__meta block first-letter:uppercase">{{ alikeText(row) }}</span>
          </span>
          <RouterLink class="neo-textlink" :to="customerRoute(row.customer)">{{ __('Their page') }} →</RouterLink>
        </div>
        <div class="neo-choices mt-3" role="radiogroup" :aria-label="__('Is it the same customer?')">
          <label v-for="row in alike" :key="row.customer" class="neo-choice">
            <input v-model="same" type="radio" name="same-customer" :value="row.customer" />
            <span class="min-w-0">
              <span class="neo-line__name block">{{ alike.length === 1 ? __('It is this customer') : __('It is {0}', [row.name]) }}</span>
              <span class="neo-line__meta block">{{ __('The account opens on their record. Their orders, prices and group stay.') }}</span>
            </span>
          </label>
          <label class="neo-choice">
            <input v-model="same" type="radio" name="same-customer" :value="ANOTHER" />
            <span class="min-w-0">
              <span class="neo-line__name block">{{ __('It is another company') }}</span>
              <span class="neo-line__meta block">{{ __('Correct the name or the VAT number first: two records alike get mixed up.') }}</span>
            </span>
          </label>
        </div>
        <p v-if="known && !known.knows_them" class="neo-help mb-0 mt-3 !text-ink-amber-7">
          {{ __('{0} is not an address of {1}. Make sure they work there: the account shows its orders and its prices.', [detail.email, known.name]) }}
        </p>
        <p v-if="known?.kept_out" class="neo-help mb-0 mt-3 !text-ink-amber-7">
          {{ __('{0} does not admit their group, {1}: they could not sign in there. Change their group on their page first.', [detail.shop, known.group]) }}
        </p>
        <p v-if="same === ANOTHER && sameEmail" class="neo-help mb-0 mt-3">
          {{ __('That customer has the same e-mail address. Change it on their page, or open the account on their record.') }}
        </p>
        <form v-else-if="same === ANOTHER" class="neo-field-grid neo-field-grid--stack mt-3 items-end" @submit.prevent="correctIt">
          <TextInput v-model="typed.company" :label="__('Company', null, 'A business account request')" :maxlength="140" />
          <div class="flex min-w-0 items-end gap-2">
            <TextInput v-model="typed.tax_id" class="min-w-0 flex-1" :label="__('VAT number')" :maxlength="140" />
            <Button type="submit" variant="outline" :label="__('Correct', null, 'Change the name of a company')" :loading="correct.loading" :disabled="!typed.company.trim()" />
          </div>
        </form>
      </section>

      <p class="neo-eyebrow neo-section !mt-0"><span class="neo-num">{{ sections.who }}</span>{{ __('Who asks') }}</p>
      <dl class="neo-field-grid neo-field-grid--facts m-0">
        <div v-for="[label, value] in who" :key="label" class="neo-row justify-between">
          <dt class="neo-line__meta shrink-0">{{ label }}</dt>
          <dd class="m-0 min-w-0 text-end text-base-medium [overflow-wrap:anywhere]" dir="auto">{{ value }}</dd>
        </div>
      </dl>

      <template v-if="sections.places">
        <p class="neo-eyebrow neo-section"><span class="neo-num">{{ sections.places }}</span>{{ __('Their addresses') }}</p>
        <dl class="neo-field-grid neo-field-grid--facts m-0">
          <div v-for="([label, lines], index) in places" :key="index" class="neo-row items-start justify-between">
            <dt class="neo-line__meta">{{ label }}</dt>
            <dd class="m-0 min-w-0 whitespace-pre-line text-end text-base-medium [overflow-wrap:anywhere]" dir="auto">{{ lines.join('\n') || '—' }}</dd>
          </div>
        </dl>
      </template>

      <template v-if="sections.people">
        <p class="neo-eyebrow neo-section"><span class="neo-num">{{ sections.people }}</span>{{ __('Other people') }}</p>
        <div v-for="person in people" :key="person.email ?? person.name" class="neo-row">
          <span class="min-w-0 flex-1">
            <span class="neo-line__name block break-words">{{ person.name }}</span>
            <span class="neo-line__meta block break-words">{{ [person.role, person.email].filter(Boolean).join(' · ') }}</span>
          </span>
          <span v-if="person.signs_in" class="neo-tag">{{ __('Will sign in') }}</span>
        </div>
      </template>

      <template v-if="sections.message">
        <p class="neo-eyebrow neo-section"><span class="neo-num">{{ sections.message }}</span>{{ __('Their message') }}</p>
        <p class="neo-card neo-card--sand m-0 whitespace-pre-line !px-[18px] !py-3.5 text-p-base [overflow-wrap:anywhere]" dir="auto">{{ detail.message }}</p>
      </template>

      <template v-if="sections.group">
        <p class="neo-eyebrow neo-section"><span class="neo-num">{{ sections.group }}</span>{{ __('Their group') }}</p>
        <p v-if="known" class="m-0 text-p-base"><strong>{{ known.group }}</strong> · {{ __('the one of their record') }}</p>
        <div v-else class="neo-field-grid neo-field-grid--stack items-start">
          <div class="min-w-0">
            <Select
              v-model="group"
              class="w-full"
              :options="detail.groups.map((row) => ({ label: row.group, value: row.group }))"
              :placeholder="__('Choose a group')"
              :aria-label="__('Their group')"
              :disabled="isBusy"
            />
            <p v-if="detail.admitted" class="neo-help m-0 mt-1.5">
              {{ detail.groups.length ? __('The groups {0} admits.', [detail.shop]) : __('{0} admits only groups of groups, which hold no customer. Choose others in its settings.', [detail.shop]) }}
            </p>
          </div>
          <p v-if="chosen" class="m-0 text-p-base">
            <strong class="block">{{ chosen.price_list ? __('Price list {0}', [chosen.price_list]) : __('No price list yet') }}</strong>
            <span class="text-ink-gray-6">{{ termsText(chosen) }}</span>
          </p>
        </div>
      </template>
    </template>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('This request') }}</p>
      <template v-if="detail">
        <dl class="m-0">
          <div v-for="[label, value] in about" :key="label" class="neo-row items-start justify-between">
            <dt class="text-ink-gray-6">{{ label }}</dt>
            <dd class="m-0 min-w-0 text-end text-base-medium text-ink-gray-9">{{ value }}</dd>
          </div>
        </dl>
        <p v-if="isVisitor && isWaiting && !alike.length" class="m-0 mt-3 flex items-center gap-2 text-sm text-ink-green-7">
          <span class="lucide-check size-4 shrink-0" aria-hidden="true" />{{ __('No customer looks like them') }}
        </p>
        <RouterLink v-else-if="!isVisitor || (isAccepted && detail.customer && !done)" class="neo-textlink mt-3" :to="customerRoute(detail.customer)">{{ __('Open their page', null, 'The page of a customer') }} →</RouterLink>
      </template>
      <div v-if="detail" class="mt-auto flex flex-col gap-3 pt-4">
        <template v-if="done">
          <p class="neo-help m-0">{{ done.waiting ? left : __('No request is left to answer.') }}</p>
          <Button v-if="done.next" variant="outline" size="md" class="w-full" :label="__('See the next one')" @click="key = done.next" />
        </template>
        <p v-else-if="!detail.can_answer && !isAccepted" class="neo-help m-0">{{ __('Who runs the shop answers the requests.') }}</p>
        <template v-else-if="!isAccepted">
          <p class="neo-help m-0">{{ answer.note }}</p>
          <Button variant="solid" theme="gray" size="md" class="w-full" :label="answer.label" :loading="accept.loading" :disabled="!answer.ready || isBusy" @click="acceptIt" />
          <Button v-if="isWaiting" variant="outline" size="md" class="w-full" :label="__('Refuse', null, 'A business account request')" :disabled="isBusy" @click="isRefusing = true" />
        </template>
      </div>
    </template>
  </NeoDrawer>

  <RefuseRequestDialog
    v-if="detail"
    v-model:open="isRefusing"
    :email="detail.email ?? ''"
    :lines="detail.refusal.lines"
    :loading="refuse.loading"
    @refuse="refuseIt"
  />
</template>
