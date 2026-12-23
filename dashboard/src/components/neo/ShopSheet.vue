<!-- //// Neoffice — added file (no upstream equivalent).
     A shop (design board 29): each field saves as it is changed. What the whole store decides is shown and not offered. -->
<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  Button,
  Combobox,
  DateTimePicker,
  Select,
  SettingsBody,
  SettingsHeader,
  Skeleton,
  Switch,
  TabButtons,
  Textarea,
  TextInput,
  dayjs,
  toast,
} from 'frappe-ui'
import NeoTagPicker from './NeoTagPicker.vue'
import { useAdminRead } from '../../data/api'
import { bootValue, language } from '../../data/boot'
import { errorMessage } from '../../data/errors'
import { count, monthName } from '../../data/format'
import { DAY_FORMAT } from '../../data/giftCards'
import { callShops, canVisitShop, shopState } from '../../data/shops'
import { domainStateOf, servesThisPage } from '../../utils/shopAddress'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'
import { useEscapeBack } from '../../utils/escapeBack'
import { timeZoneName } from '../../utils/timeZoneName'

const NONE = 'none'
// The field stops there: the count is said when the end is near.
const MESSAGE_MAX = 500
// No comma before the hour: the picker would refuse a day typed alone, the way it shows it.
const MOMENT_FORMAT = `${DAY_FORMAT} HH:mm`

const props = defineProps({
  shop: { type: String, required: true },
  choices: { type: Object, default: null },
  active: { type: Boolean, default: true },
})
const emit = defineEmits(['back', 'saved', 'go-products'])

const request = useAdminRead('shops.get_shop', { params: () => ({ shop: props.shop }), quiet: true })
const detail = ref(null)
// A new title renames the shop: what follows is said to its new name.
const nameNow = () => detail.value?.name ?? props.shop
const typed = reactive({ title: '', domain: '', message: '', ends: '' })
// What each typed field is compared with: the last answer of the server.
const kept = (answer) => ({
  title: answer.title,
  domain: answer.domain,
  message: answer.maintenance.message,
  ends: answer.maintenance.ends ?? '',
})
const errors = reactive({})
const state = ref('')
const domainNote = ref('')
const isChecking = ref(false)

function show(answer) {
  // What is being typed in another field is not replaced by the answer to this one.
  const before = detail.value && kept(detail.value)
  for (const [key, value] of Object.entries(kept(answer))) if (!before || typed[key] === before[key]) typed[key] = value
  detail.value = answer
  // An hour typed for a shop that is open closes nothing, and must not be the one of its next closing.
  if (!answer.maintenance.on) typed.ends = ''
}
watch(() => request.data, (data) => {
  if (!data) return
  const isFirst = !detail.value
  show(data)
  if (isFirst) checkDomain(false)
})
let isGone = false
onBeforeUnmount(() => (isGone = true))

// One write at a time: the call is shared, and a second one would abort the first.
let queue = Promise.resolve()
function write(field, method, params = {}) {
  state.value = 'saving'
  errors.groups = ''
  queue = queue.then(async () => {
    const { data, error } = await callShops(method, { shop: nameNow(), ...params })
    errors[field] = error ? errorMessage(error) : ''
    state.value = error ? '' : 'saved'
    // The settings were closed on a field still being saved: its refusal has no place left but here.
    if (error && isGone) toast.error(errors[field])
    if (data) {
      show(data)
      emit('saved')
    }
    return !error
  })
  return queue
}
// It stays open behind the other settings, and some of them speak on it: who may ask for a quote.
watch(() => props.active, (isActive) => {
  if (isActive) queue = queue.then(() => request.reload()).catch(() => {})
})
const save = (field, values) => write(field, 'save_shop', { values: JSON.stringify(values) })

function saveTyped(field) {
  const value = typed[field].trim()
  if (!detail.value || value === detail.value[field]) {
    if (detail.value) typed[field] = value
    errors[field] = ''
    return Promise.resolve(true)
  }
  if (field === 'domain') domainNote.value = ''
  return save(field, { [field]: value }).then((isSaved) => {
    if (!isSaved) return false
    typed[field] = detail.value[field]
    if (field === 'domain') checkDomain(false)
    return true
  })
}

async function leave() {
  if (!detail.value) return emit('back', nameNow())
  // A switch just turned is still being saved: the list behind reads what it gives, and its refusal is read here.
  if (state.value === 'saving' && !(await queue)) return
  const isKept = (await saveTyped('title')) && (await saveTyped('domain')) && (await saveMessage()) && (await saveEnds())
  if (isKept) return emit('back', nameNow())
  const leaves = await askConfirm({
    title: __('Discard changes?'),
    message: __('What you entered here is not saved.'),
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
  if (leaves) emit('back', nameNow())
}
const head = ref(null)
const backButton = ref(null)
useEscapeBack(() => head.value, leave)
// The line that was clicked is gone: the keyboard goes on from the way back.
onMounted(() => backButton.value.focus({ preventScroll: true }))

async function checkDomain(isAsked = true) {
  if (!isAsked && servesThisPage(detail.value)) return
  const { domain, domain_state: before } = detail.value
  isChecking.value = true
  const { data, error } = await callShops('check_shop_domain', { shop: nameNow() })
  isChecking.value = false
  // The domain changed meanwhile: this answer speaks of the former one.
  if (detail.value.domain !== domain) return
  if (error) {
    if (isAsked) domainNote.value = errorMessage(error)
    return
  }
  domainNote.value = data.message
  detail.value = { ...detail.value, https: data.https, domain_state: data.domain_state }
  if (data.domain_state !== before) emit('saved')
}
// Said of the address in use, not of one being typed or refused.
const isSecure = computed(() => detail.value.https && typed.domain === detail.value.domain)
const domainText = computed(() => {
  if (domainNote.value) return domainNote.value
  if (isChecking.value) return __('Checking the domain…')
  return detail.value.domain_state === 'unchecked' ? __('Nobody has checked this domain yet.') : __('This domain does not lead to the shop yet.')
})

// A shop for businesses needs a group: the choice waits for the first one, then both are saved.
const wantsBusiness = ref(false)
const audience = computed(() => (wantsBusiness.value ? 'business' : detail.value.audience))
function pickAudience(value) {
  errors.groups = ''
  if (value === audience.value) return
  if (value === 'business' && !detail.value.groups.length) wantsBusiness.value = true
  else {
    if (!wantsBusiness.value) save('audience', { audience: value })
    wantsBusiness.value = false
  }
}
async function pickGroups(groups) {
  if (!groups.length) {
    state.value = ''
    return (errors.groups = __('A shop for businesses keeps at least one group.'))
  }
  if (await save('groups', wantsBusiness.value ? { audience: 'business', groups } : { groups })) wantsBusiness.value = false
}

const named = (names) => names.map((name) => ({ label: name, value: name }))
// The stored value stays in its list even when it is no longer offered (a list switched off, a page withdrawn).
function withCurrent(options, value, label = value) {
  return !value || options.some((option) => option.value === value) ? options : [...options, { label, value }]
}
const groupOptions = computed(() => named(props.choices?.customer_groups ?? []))
// A shop for businesses offers one of its groups when a request is approved; an open one names where whoever signs up goes, and
// the store's own group stands for « none of its own ».
const usualGroup = computed(() => props.choices?.new_customer_group || '')
const newAccountOptions = computed(() => {
  if (audience.value === 'business') {
    return [{ label: __('Chosen when approving'), value: NONE }, ...withCurrent(named(detail.value.groups), detail.value.new_account_group)]
  }
  const others = (props.choices?.customer_groups ?? []).filter((name) => name !== usualGroup.value)
  return [{ label: usualGroup.value || __('Not set'), value: NONE }, ...withCurrent(named(others), newAccountGroup.value === NONE ? '' : newAccountGroup.value)]
})
const newAccountGroup = computed(() => {
  const group = detail.value.new_account_group
  return !group || (audience.value !== 'business' && group === usualGroup.value) ? NONE : group
})
const listOptions = computed(() => [
  { label: props.choices?.public_price_label ?? __('Public price'), value: NONE },
  ...withCurrent(named((props.choices?.price_lists ?? []).map((list) => list.name)), detail.value.price_list),
])
// The pages every shop has and this one's own; several can share a title, so the address is written under it.
const pageOptions = computed(() => [
  { label: __("The website's home page"), value: NONE },
  ...withCurrent(
    (props.choices?.pages ?? []).filter((page) => !page.shop || [props.shop, nameNow()].includes(page.shop)).map((page) => ({
      label: page.title,
      value: page.name,
      description: page.route ? `/${page.route}` : undefined,
    })),
    detail.value.home_page,
    detail.value.home_page_title,
  ),
])
const languageOptions = computed(() => (props.choices?.languages ?? []).map((language) => ({ label: language.name, value: language.code })))

async function pickCatalogue(value) {
  if (value === detail.value.catalogue) return
  if (value === 'chosen' && detail.value.state === 'online') {
    const confirmed = await askConfirm({
      title: __('Sell only the products chosen for it?'),
      message: __('The products not chosen for this shop leave it at once. You can go back to the whole catalogue.'),
      confirmLabel: __('Only the chosen products'),
      cancelLabel: __('Cancel'),
    })
    if (!confirmed) return
  }
  save('catalogue', { catalogue: value })
}

const BUYING_OPTIONS = [
  { label: __('Online', null, 'How one buys in a shop'), value: 'online' },
  { label: __('On quotation', null, 'How one buys in a shop'), value: 'quote' },
  { label: __('Catalogue only', null, 'How one buys in a shop'), value: 'catalogue' },
]
// Who may ask for a quote is chosen once for the whole store: said here, before a shop sells on quotation to nobody.
const QUOTE_TEXT = {
  everyone: __('On quotation: the cart leaves as a request, nobody pays online.'),
  wholesale: __('On quotation: only wholesale customers can ask for a quote, as set for all shops in “{0}”.', [__('Checkout flow')]),
  nobody: __('On quotation: nobody can order here, nor ask for a quote, while quote requests are off in “{0}”.', [__('Checkout flow')]),
}
const buyingTexts = computed(() => [
  __('Online: a cart and a payment.'),
  QUOTE_TEXT[detail.value.quote_requests] ?? QUOTE_TEXT.everyone,
  __('Catalogue only: one looks, there is no cart.'),
])
function pickBuying(value) {
  if (value && value !== detail.value.buying) save('buying', { buying: value })
}

const isStoreWide = (key) => detail.value.store_wide.includes(key)
const pricesText = computed(() => {
  if (isStoreWide('hide_prices')) return __('The prices are shown to nobody, in any shop: this is set for the whole store.')
  return __('They see them once signed in.')
})

const setState = (value) => write('state', 'set_shop_state', { state: value })
// No state goes with the words or the hour: the shop may have opened by itself since this sheet was read.
async function saveClosure(field, values) {
  const isSaved = await write(field, 'set_shop_state', values)
  if (isSaved && !detail.value.maintenance.on) toast.info(__('This shop is open again.'))
  return isSaved
}
function saveMessage() {
  const { on, message } = detail.value.maintenance
  return !on || typed.message === message || saveClosure('state', { message: typed.message })
}
// The day comes before the hour: a moment being picked is sent once its calendar closes.
let isPicking = false
const opensNow = ref('')
// The hour is the shop's, wherever the merchant is.
const zone = bootValue('system_time_zone', '')
const zoneName = timeZoneName(zone, language)
const endsHint = computed(() => {
  if (!typed.ends) return __('Without a time, it stays closed until you open it again.')
  return zoneName
    ? __('It opens again by itself at that time ({0}).', [zoneName])
    : __('It opens again by itself at that time.')
})
const timeOfTheShop = () => (zone ? dayjs().tz(zone) : dayjs()).format('YYYY-MM-DD HH:mm:ss')
function onPicker(isOpen) {
  isPicking = isOpen
  if (isOpen) opensNow.value = timeOfTheShop()
  else saveEnds()
}
function pickEnds(value) {
  typed.ends = value ?? ''
  if (!isPicking) saveEnds()
}
function saveEnds() {
  const { on, ends } = detail.value.maintenance
  if (!on || typed.ends === (ends ?? '')) {
    errors.ends = ''
    return true
  }
  return saveClosure('ends', { ends: typed.ends })
}
async function takeOffline() {
  const confirmed = await askConfirm({
    title: __('Take {0} offline?', [detail.value.title]),
    message: __('Its visitors no longer see it. Its settings, products and orders stay.'),
    confirmLabel: __('Take offline'),
    cancelLabel: __('Cancel'),
  })
  if (confirmed) setState('offline')
}

const pill = computed(() => shopState(detail.value))
const isOffline = computed(() => detail.value.state === 'offline')
const canVisit = computed(() => canVisitShop(detail.value))
const productsText = computed(() =>
  detail.value.products === 1 ? __('1 product') : __('{0} products', [count(detail.value.products)]),
)
// Its address, then what it holds, on one line under its name.
const facts = computed(() => {
  const { card } = detail.value
  const month = monthName(Number(card.month.slice(5)))
  const orders = card.orders_this_month
  return [
    detail.value.domain,
    productsText.value,
    detail.value.audience === 'business' && (card.resellers === 1 ? __('1 reseller') : __('{0} resellers', [count(card.resellers)])),
    orders === 1 ? __('1 order in {0}', [month]) : __('{0} orders in {1}', [count(orders), month]),
  ]
    .filter(Boolean)
    .join(' · ')
})
</script>

<template>
  <SettingsHeader>
    <div ref="head" class="neo-sheet-head">
      <p class="m-0 flex items-center gap-3">
        <button ref="backButton" type="button" class="neo-back" @click="leave">
          <span class="lucide-arrow-left size-4 rtl:-scale-x-100" aria-hidden="true" />{{ __('Shops') }}
        </button>
        <span class="neo-help" aria-live="polite">{{ state === 'saved' ? __('Saved') : state && __('Saving…') }}</span>
      </p>
      <div class="flex items-start justify-between gap-4">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h2 class="m-0 min-w-0 break-words text-lg-semibold text-ink-gray-8">{{ detail?.title ?? shop }}</h2>
            <span v-if="detail" class="neo-pill" :class="`neo-pill--${pill.tone}`">{{ pill.label }}</span>
          </div>
          <p v-if="detail" class="neo-line__meta m-0 mt-1 break-words">{{ facts }}</p>
        </div>
        <template v-if="detail">
          <Button v-if="isOffline" class="shrink-0" variant="solid" theme="gray" size="md" :label="__('Put the shop online')" @click="setState('online')" />
          <Button
            v-else-if="canVisit"
            class="shrink-0"
            variant="subtle"
            size="md"
            icon-left="lucide-external-link"
            :label="__('See')"
            :aria-label="__('See the shop')"
            :href="detail.view_url"
          />
        </template>
      </div>
    </div>
  </SettingsHeader>

  <SettingsBody>
    <p v-if="request.error && !detail" class="neo-note mt-4">
      {{ __('These could not be loaded.') }}
      <Button :label="__('Try again')" variant="ghost" @click="request.reload()" />
    </p>
    <div v-else-if="!detail" class="flex flex-col gap-3 pt-4" aria-hidden="true">
      <Skeleton v-for="row in 6" :key="row" class="h-14 w-full rounded-lg" />
    </div>

    <div v-else class="neo-set">
      <h3 class="neo-eyebrow neo-section">{{ __('Address', null, 'A shop on the web') }}</h3>
      <div class="neo-set__row">
        <label for="shop-title" class="neo-set__text neo-line__name">{{ __('Name') }}</label>
        <div class="neo-set__field">
          <TextInput id="shop-title" v-model="typed.title" class="w-full" :aria-invalid="Boolean(errors.title)" @change="saveTyped('title')" />
          <p v-if="errors.title" class="neo-error" role="alert">{{ errors.title }}</p>
        </div>
      </div>
      <div class="neo-set__row flex-wrap">
        <label for="shop-domain" class="neo-set__text">
          <span class="neo-line__name">{{ __('Domain') }}</span>
          <span v-if="isSecure" class="neo-line__meta">{{ __('Secure connection (HTTPS).') }}</span>
        </label>
        <div class="neo-set__field">
          <TextInput
            id="shop-domain"
            v-model="typed.domain"
            class="w-full"
            autocapitalize="off"
            spellcheck="false"
            :aria-invalid="Boolean(errors.domain)"
            @change="saveTyped('domain')"
          >
            <template v-if="isSecure" #suffix><span class="lucide-check size-4 text-ink-gray-6" aria-hidden="true" /></template>
          </TextInput>
          <p v-if="errors.domain" class="neo-error" role="alert">{{ errors.domain }}</p>
        </div>
        <div v-if="domainStateOf(detail) !== 'ok' || domainNote" class="neo-note w-full items-center">
          <span class="lucide-info size-4 shrink-0" aria-hidden="true" />
          <span class="min-w-0 flex-1" aria-live="polite">{{ domainText }}</span>
          <Button variant="outline" :label="__('Check the domain')" :loading="isChecking" @click="checkDomain()" />
        </div>
      </div>

      <h3 class="neo-eyebrow neo-section">{{ __('Who can buy') }}</h3>
      <div class="neo-set__row">
        <div class="neo-set__text">
          <span class="neo-line__name">{{ __('The buyers') }}</span>
          <span v-if="audience === 'business' && !detail.login_required" class="neo-line__meta">
            {{ __('A visitor sees the catalogue. They neither buy nor sign up: they ask for an account.') }}
          </span>
          <p v-if="errors.audience" class="neo-error" role="alert">{{ errors.audience }}</p>
        </div>
        <TabButtons
          class="neo-set__choice"
          :model-value="audience"
          :options="[
            { label: __('Everyone'), value: 'everyone' },
            { label: __('Businesses'), value: 'business' },
          ]"
          @update:model-value="pickAudience"
        />
      </div>
      <div v-if="audience === 'business'" class="neo-set__row">
        <div class="neo-set__text">
          <span class="neo-line__name">{{ __('Admitted groups') }}</span>
          <p v-if="errors.groups" class="neo-error" role="alert">{{ errors.groups }}</p>
          <span v-else-if="wantsBusiness" class="neo-line__meta">{{ __('Admit a first group: the shop then opens to its customers only.') }}</span>
        </div>
        <NeoTagPicker class="neo-set__field" :model-value="detail.groups" :options="groupOptions" :add-label="__('Admit a group')" @update:model-value="pickGroups" />
      </div>
      <div class="neo-set__row">
        <label for="shop-login" class="neo-set__text">
          <span class="neo-line__name">{{ __('Sign in to see the shop') }}</span>
          <span class="neo-line__meta">{{ __('Its products and its cart ask a visitor to sign in. The other pages of the website stay open.') }}</span>
          <span v-if="errors.login" class="neo-error" role="alert">{{ errors.login }}</span>
        </label>
        <Switch
          id="shop-login"
          size="sm"
          :aria-label="__('Sign in to see the shop')"
          :model-value="detail.login_required"
          @update:model-value="save('login', { login_required: $event ? 1 : 0 })"
        />
      </div>
      <div v-if="!wantsBusiness" class="neo-set__row">
        <div class="neo-set__text">
          <span class="neo-line__name">{{ __('Group of a new account') }}</span>
          <span v-if="audience === 'business'" class="neo-line__meta">{{ __('Offered when you approve a request.') }}</span>
          <p v-if="errors.new_account_group" class="neo-error" role="alert">{{ errors.new_account_group }}</p>
        </div>
        <Select
          class="neo-set__field"
          :aria-label="__('Group of a new account')"
          :options="newAccountOptions"
          :model-value="newAccountGroup"
          @update:model-value="save('new_account_group', { new_account_group: $event === NONE ? null : $event })"
        />
      </div>

      <h3 class="neo-eyebrow neo-section">{{ __('How one buys here') }}</h3>
      <div class="neo-set__row">
        <div class="neo-set__text">
          <span class="neo-line__name">{{ __('The order', null, 'How one buys in a shop') }}</span>
          <span v-for="text in buyingTexts" :key="text" class="neo-line__meta">{{ text }}</span>
          <span v-if="isStoreWide('buying')" class="neo-line__meta">{{ __('Online purchase is switched off for every shop, in the Website space.') }}</span>
          <p v-if="errors.buying" class="neo-error" role="alert">{{ errors.buying }}</p>
        </div>
        <TabButtons
          class="neo-set__choice"
          :model-value="detail.buying"
          :options="BUYING_OPTIONS.map((option) => ({ ...option, disabled: isStoreWide('buying') }))"
          @update:model-value="pickBuying"
        />
      </div>

      <h3 class="neo-eyebrow neo-section">{{ __('Prices and catalogue') }}</h3>
      <div class="neo-set__row">
        <div class="neo-set__text">
          <span class="neo-line__name">{{ __('Price list') }}</span>
          <span class="neo-line__meta">
            {{ detail.is_main ? __('The main shop always sells at the public price.') : __("A customer's own prices come first.") }}
          </span>
          <p v-if="errors.price_list" class="neo-error" role="alert">{{ errors.price_list }}</p>
        </div>
        <strong v-if="detail.is_main" class="neo-line__name shrink-0">{{ choices?.public_price_label ?? __('Public price') }}</strong>
        <Combobox
          v-else
          class="neo-set__field"
          :aria-label="__('Price list')"
          :options="listOptions"
          :model-value="detail.price_list || NONE"
          :empty-text="__('No results')"
          @update:model-value="$event && save('price_list', { price_list: $event === NONE ? null : $event })"
        />
      </div>
      <div class="neo-set__row">
        <label for="shop-prices" class="neo-set__text">
          <span class="neo-line__name">{{ __('Hide prices from visitors') }}</span>
          <span class="neo-line__meta">{{ pricesText }}</span>
          <span v-if="errors.hide_prices" class="neo-error" role="alert">{{ errors.hide_prices }}</span>
        </label>
        <Switch
          id="shop-prices"
          size="sm"
          :aria-label="__('Hide prices from visitors')"
          :disabled="isStoreWide('hide_prices')"
          :model-value="detail.hide_prices"
          @update:model-value="save('hide_prices', { hide_prices: $event ? 1 : 0 })"
        />
      </div>
      <div class="neo-set__row">
        <div class="neo-set__text">
          <span class="neo-line__name">{{ __('The catalogue', null, 'What a shop sells') }}</span>
          <button v-if="detail.catalogue === 'chosen'" type="button" class="neo-textlink" @click="emit('go-products', detail)">
            {{ __('{0} · choose them', [productsText]) }} →
          </button>
          <span v-else class="neo-line__meta">{{ productsText }}</span>
          <p v-if="errors.catalogue" class="neo-error" role="alert">{{ errors.catalogue }}</p>
        </div>
        <TabButtons
          class="neo-set__choice"
          :model-value="detail.catalogue"
          :options="[
            { label: __('Everything', null, 'What a shop sells'), value: 'all' },
            { label: __('Chosen products', null, 'What a shop sells'), value: 'chosen' },
          ]"
          @update:model-value="pickCatalogue"
        />
      </div>

      <h3 class="neo-eyebrow neo-section">{{ __('Page and languages') }}</h3>
      <div class="neo-set__row">
        <div class="neo-set__text">
          <span class="neo-line__name">{{ __('Home page') }}</span>
          <p v-if="errors.home_page" class="neo-error" role="alert">{{ errors.home_page }}</p>
        </div>
        <Combobox
          class="neo-set__field"
          :aria-label="__('Home page')"
          :options="pageOptions"
          :model-value="detail.home_page || NONE"
          :empty-text="__('No results')"
          @update:model-value="$event && save('home_page', { home_page: $event === NONE ? null : $event })"
        />
      </div>
      <div class="neo-set__row">
        <div class="neo-set__text">
          <span class="neo-line__name">{{ __('Languages besides its own') }}</span>
          <p v-if="errors.languages" class="neo-error" role="alert">{{ errors.languages }}</p>
        </div>
        <NeoTagPicker
          class="neo-set__field"
          :model-value="detail.language_codes"
          :options="languageOptions"
          :add-label="__('Add a language')"
          @update:model-value="save('languages', { languages: $event })"
        />
      </div>

      <template v-if="!isOffline">
        <h3 class="neo-eyebrow neo-section">{{ __('Maintenance', null, 'A shop') }}</h3>
        <div class="neo-set__row">
          <label for="shop-closed" class="neo-set__text">
            <span class="neo-line__name">{{ __('Close the shop for a while') }}</span>
            <span class="neo-line__meta">
              {{
                isStoreWide('maintenance')
                  ? __('Every shop is closed at the moment, in the Website space.')
                  : __('You and your team still see it. Nobody can order.')
              }}
            </span>
            <span v-if="errors.state" class="neo-error" role="alert">{{ errors.state }}</span>
          </label>
          <Switch
            id="shop-closed"
            size="sm"
            :aria-label="__('Close the shop for a while')"
            :disabled="isStoreWide('maintenance')"
            :model-value="detail.maintenance.on"
            @update:model-value="setState($event ? 'maintenance' : 'online')"
          />
        </div>
        <template v-if="detail.maintenance.on && !isStoreWide('maintenance')">
          <div class="neo-set__row neo-set__row--stack">
            <p class="m-0 flex items-baseline justify-between gap-3">
              <label for="shop-message" class="neo-line__name">{{ __('What the visitor reads') }}</label>
              <span v-if="typed.message.length > MESSAGE_MAX - 100" id="shop-message-count" class="neo-help">{{ typed.message.length }} / {{ MESSAGE_MAX }}</span>
            </p>
            <Textarea
              id="shop-message"
              v-model="typed.message"
              class="w-full"
              :rows="2"
              :maxlength="MESSAGE_MAX"
              aria-describedby="shop-message-count"
              @change="saveMessage"
            />
          </div>
          <div class="neo-set__row">
            <label for="shop-ends" class="neo-set__text">
              <span class="neo-line__name">{{ __('Reopening', null, 'A shop closed for a while') }}</span>
              <span v-if="!errors.ends" class="neo-line__meta">{{ endsHint }}</span>
              <span v-if="errors.ends" class="neo-error" role="alert">{{ errors.ends }}</span>
            </label>
            <DateTimePicker
              id="shop-ends"
              class="neo-set__field"
              align="end"
              :format="MOMENT_FORMAT"
              :min="opensNow || undefined"
              :placeholder="__('Day and time')"
              :model-value="typed.ends"
              @update:model-value="pickEnds"
              @update:open="onPicker"
            />
          </div>
        </template>
        <div v-if="!detail.is_main" class="neo-set__row">
          <div class="neo-set__text">
            <span class="neo-line__name">{{ __('Take this shop offline') }}</span>
            <span class="neo-line__meta">{{ __('Its visitors no longer see it. Its settings, products and orders stay.') }}</span>
          </div>
          <Button class="shrink-0" variant="subtle" theme="gray" size="md" :label="__('Take offline')" @click="takeOffline" />
        </div>
      </template>
      <p v-else-if="errors.state" class="neo-error" role="alert">{{ errors.state }}</p>
    </div>
  </SettingsBody>
</template>
