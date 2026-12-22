<!-- //// Neoffice — added file (no upstream equivalent).
     A shop (design board 02): each field saves as it is changed; a refused one keeps what was typed, with the reason under it. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { Button, Combobox, Select, Skeleton, Switch, TabButtons, TextInput } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import NeoTagPicker from './NeoTagPicker.vue'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count, monthName } from '../../data/format'
import { callShops, canVisitShop, shopState } from '../../data/shops'
import { domainStateOf, servesThisPage } from '../../utils/shopAddress'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const NONE = 'none'

const props = defineProps({
  shop: { type: String, required: true },
  choices: { type: Object, default: null },
})
const emit = defineEmits(['saved', 'go-products'])
const open = defineModel('open', { type: Boolean, required: true })

const request = useAdminRead('shops.get_shop', { params: () => ({ shop: props.shop }), quiet: true })
const detail = ref(null)
// A new title renames the shop: what follows is said to its new name.
const nameNow = () => detail.value?.name ?? props.shop
const typed = reactive({ title: '', domain: '', message: '' })
const errors = reactive({})
const state = ref('')
const domainNote = ref('')
const isChecking = ref(false)

function show(answer) {
  // What is being typed in another field is not replaced by the answer to this one.
  const before = detail.value
  for (const [key, value] of [['title', answer.title], ['domain', answer.domain], ['message', answer.maintenance.message]]) {
    if (!before || typed[key] === (key === 'message' ? before.maintenance.message : before[key])) typed[key] = value
  }
  detail.value = answer
}
watch(() => request.data, (data) => {
  if (!data) return
  const isFirst = !detail.value
  show(data)
  if (isFirst) checkDomain(false)
})
// The domain is looked at each time the shop is opened: the page says what is true now.
watch(open, (isOpen) => isOpen && detail.value && checkDomain(false))

// One write at a time: the call is shared, and a second one would abort the first.
let queue = Promise.resolve()
function write(field, method, params = {}) {
  state.value = 'saving'
  errors.groups = ''
  queue = queue.then(async () => {
    const { data, error } = await callShops(method, { shop: nameNow(), ...params })
    errors[field] = error ? errorMessage(error) : ''
    state.value = error ? '' : 'saved'
    if (data) {
      show(data)
      emit('saved')
    }
    return !error
  })
  return queue
}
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

async function beforeClose() {
  if (!detail.value) return true
  const kept = (await saveTyped('title')) && (await saveTyped('domain')) && (await saveMessage())
  if (kept) return true
  const leaves = await askConfirm({
    title: __('Discard changes?'),
    message: __('The name or the domain you typed is not saved.'),
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
  // The window is kept for the next opening: it must not bring back what was given up.
  if (leaves) {
    Object.assign(typed, { title: detail.value.title, domain: detail.value.domain, message: detail.value.maintenance.message })
    for (const field of ['title', 'domain', 'state']) errors[field] = ''
  }
  return leaves
}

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
  if (!groups.length) return (errors.groups = __('A shop for businesses keeps at least one group.'))
  if (await save('groups', wantsBusiness.value ? { audience: 'business', groups } : { groups })) wantsBusiness.value = false
}

const named = (names) => names.map((name) => ({ label: name, value: name }))
// The stored value stays in its list even when it is no longer offered (a list switched off, a page withdrawn).
function withCurrent(options, value, label = value) {
  return !value || options.some((option) => option.value === value) ? options : [...options, { label, value }]
}
const groupOptions = computed(() => named(props.choices?.customer_groups ?? []))
const newAccountOptions = computed(() => [
  { label: __('Chosen when approving'), value: NONE },
  ...withCurrent(named(detail.value.groups), detail.value.new_account_group),
])
const listOptions = computed(() => [
  { label: props.choices?.public_price_label ?? __('Public price'), value: NONE },
  ...withCurrent(named((props.choices?.price_lists ?? []).map((list) => list.name)), detail.value.price_list),
])
// The pages every shop has and this one's own; several can share a title, so the address is written under it.
const pageOptions = computed(() => [
  { label: __("The website's own home page"), value: NONE },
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

const setState = (value, extra = {}) => write('state', 'set_shop_state', { state: value, ...extra })
function saveMessage() {
  const { on, message } = detail.value.maintenance
  return !on || typed.message === message || setState('maintenance', { message: typed.message })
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
const rows = computed(() => [
  ...(detail.value.audience === 'business' ? [[__('Resellers'), detail.value.card.resellers]] : []),
  [__('Products on sale'), detail.value.card.products_on_sale],
  [__('Orders in {0}', [monthName(Number(detail.value.card.month.slice(5)))]), detail.value.card.orders_this_month],
])
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="__('Shop')" :title="detail?.title ?? shop" :before-close="beforeClose">
    <p v-if="request.error && !detail" class="neo-note">
      {{ __('These could not be loaded.') }}
      <Button :label="__('Try again')" variant="ghost" @click="request.reload()" />
    </p>
    <div v-else-if="!detail" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 5" :key="row" class="h-14 w-full rounded-lg" />
    </div>

    <template v-else>
      <p class="neo-eyebrow neo-section !mt-0">{{ __('Address', null, 'A shop on the web') }}</p>
      <div class="neo-field-grid neo-field-grid--stack">
        <label class="neo-help block">
          {{ __('Name') }}
          <TextInput v-model="typed.title" class="mt-1 w-full" :aria-invalid="Boolean(errors.title)" @change="saveTyped('title')" />
          <span v-if="errors.title" class="neo-error" role="alert">{{ errors.title }}</span>
        </label>
        <div>
          <label class="neo-help block">
            <span class="flex justify-between gap-2">
              {{ __('Domain') }}
              <strong v-if="detail.https" class="flex items-center gap-1 text-ink-green-7">
                <span class="lucide-check size-3.5" aria-hidden="true" />HTTPS
              </strong>
            </span>
            <TextInput
              v-model="typed.domain"
              class="mt-1 w-full"
              autocapitalize="off"
              spellcheck="false"
              :aria-invalid="Boolean(errors.domain)"
              @change="saveTyped('domain')"
            />
          </label>
          <span v-if="errors.domain" class="neo-error" role="alert">{{ errors.domain }}</span>
        </div>
      </div>
      <div v-if="domainStateOf(detail) !== 'ok' || domainNote" class="neo-note mt-2 items-center">
        <span class="lucide-info size-4 shrink-0" aria-hidden="true" />
        <span class="min-w-0 flex-1" aria-live="polite">{{ domainText }}</span>
        <Button variant="outline" :label="__('Check the domain')" :loading="isChecking" @click="checkDomain()" />
      </div>

      <p class="neo-eyebrow neo-section">{{ __('Who can buy') }}</p>
      <TabButtons
        :model-value="audience"
        :options="[
          { label: __('Everyone'), value: 'everyone' },
          { label: __('Businesses only'), value: 'business' },
        ]"
        @update:model-value="pickAudience"
      />
      <p v-if="errors.audience" class="neo-error" role="alert">{{ errors.audience }}</p>
      <template v-if="audience === 'business'">
        <p class="neo-help mt-1">
          {{ __('A visitor sees the catalogue. They neither buy nor sign up: they ask for an account.') }}
        </p>

        <p class="neo-eyebrow neo-section">{{ __('Who signs in') }}</p>
        <div class="neo-field-grid neo-field-grid--stack">
          <div class="min-w-0">
            <p class="neo-label mb-1 mt-0">{{ __('Admitted groups') }}</p>
            <NeoTagPicker
              :model-value="detail.groups"
              :options="groupOptions"
              :add-label="__('Admit a group')"
              @update:model-value="pickGroups"
            />
            <p v-if="errors.groups" class="neo-error" role="alert">{{ errors.groups }}</p>
            <p v-else-if="wantsBusiness" class="neo-help mt-1">
              <strong>{{ __('Admit a first group: the shop then opens to its customers only.') }}</strong>
            </p>
          </div>
          <div v-if="!wantsBusiness" class="min-w-0">
            <label class="neo-help mb-1 block">{{ __('Group offered to a new account') }}</label>
            <Select
              class="w-full"
              :options="newAccountOptions"
              :model-value="detail.new_account_group || NONE"
              @update:model-value="save('new_account_group', { new_account_group: $event === NONE ? null : $event })"
            />
            <p v-if="errors.new_account_group" class="neo-error" role="alert">{{ errors.new_account_group }}</p>
          </div>
        </div>
      </template>

      <p class="neo-eyebrow neo-section">{{ __('Prices') }}</p>
      <div class="neo-field-grid neo-field-grid--stack">
        <div v-if="detail.is_main" class="min-w-0">
          <p class="neo-label mb-1 mt-0">{{ __("The shop's price list") }}</p>
          <strong class="block">{{ choices?.public_price_label ?? __('Public price') }}</strong>
          <p class="neo-help mt-1">{{ __('The main shop always sells at the public price.') }}</p>
        </div>
        <div v-else class="min-w-0">
          <label class="neo-help mb-1 block">{{ __("The shop's price list") }}</label>
          <Combobox
            class="w-full"
            :options="listOptions"
            :model-value="detail.price_list || NONE"
            :empty-text="__('No results')"
            @update:model-value="$event && save('price_list', { price_list: $event === NONE ? null : $event })"
          />
          <p v-if="errors.price_list" class="neo-error" role="alert">{{ errors.price_list }}</p>
          <p v-else class="neo-help mt-1">{{ __("A customer's own prices come first.") }}</p>
        </div>
        <label class="neo-line__quiet neo-switch flex items-center gap-3 self-start pt-7 !text-ink-gray-9 max-sm:pt-3">
          <Switch
            size="sm"
            :aria-label="__('Hide prices from visitors')"
            :model-value="detail.hide_prices"
            @update:model-value="save('hide_prices', { hide_prices: $event ? 1 : 0 })"
          />
          {{ __('Hide prices from visitors') }}
        </label>
      </div>

      <p class="neo-eyebrow neo-section">{{ __('Catalogue', null, 'What a shop sells') }}</p>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
        <TabButtons
          :model-value="detail.catalogue"
          :options="[
            { label: __('Whole catalogue'), value: 'all' },
            { label: __('Only the chosen products'), value: 'chosen' },
          ]"
          @update:model-value="pickCatalogue"
        />
        <button v-if="detail.catalogue === 'chosen'" type="button" class="neo-textlink" @click="emit('go-products', detail)">
          {{ __('{0} · choose them', [productsText]) }} →
        </button>
        <span v-else class="neo-help">{{ productsText }}</span>
      </div>
      <p v-if="errors.catalogue" class="neo-error" role="alert">{{ errors.catalogue }}</p>

      <p class="neo-eyebrow neo-section">{{ __('Page and languages') }}</p>
      <div class="neo-field-grid neo-field-grid--stack">
        <div class="min-w-0">
          <label class="neo-help mb-1 block">{{ __('Home page') }}</label>
          <Combobox
            class="w-full"
            :options="pageOptions"
            :model-value="detail.home_page || NONE"
            :empty-text="__('No results')"
            @update:model-value="$event && save('home_page', { home_page: $event === NONE ? null : $event })"
          />
          <p v-if="errors.home_page" class="neo-error" role="alert">{{ errors.home_page }}</p>
        </div>
        <div class="min-w-0">
          <p class="neo-label mb-1 mt-0">{{ __('Languages besides its own') }}</p>
          <NeoTagPicker
            :model-value="detail.language_codes"
            :options="languageOptions"
            :add-label="__('Add a language')"
            @update:model-value="save('languages', { languages: $event })"
          />
          <p v-if="errors.languages" class="neo-error" role="alert">{{ errors.languages }}</p>
        </div>
      </div>
    </template>

    <template v-if="detail && !detail.is_main && !isOffline" #foot>
      <Button variant="ghost" theme="gray" :label="__('Take this shop offline')" @click="takeOffline" />
    </template>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('This shop') }}</p>
      <template v-if="detail">
        <p class="neo-rail__title">{{ detail.title }}</p>
        <a v-if="canVisit" :href="detail.view_url" target="_blank" rel="noopener" class="neo-line__meta mb-3 flex items-center gap-1.5 break-all">
          {{ detail.domain }} <span class="lucide-external-link size-3.5 shrink-0" aria-hidden="true" />
        </a>
        <p v-else class="neo-line__meta m-0 mb-3 break-all">{{ detail.domain }}</p>
        <p class="m-0 mb-3"><span class="neo-pill" :class="`neo-pill--${pill.tone}`">{{ pill.label }}</span></p>
        <dl class="m-0">
          <div v-for="[label, value] in rows" :key="label" class="neo-row justify-between">
            <dt class="text-ink-gray-6">{{ label }}</dt>
            <dd class="m-0 text-base-medium tabular-nums text-ink-gray-9">{{ count(value) }}</dd>
          </div>
        </dl>
        <label v-if="!isOffline" class="neo-row neo-switch justify-between">
          <span class="text-ink-gray-6">{{ __('Maintenance', null, 'A shop') }}</span>
          <Switch
            size="sm"
            :aria-label="__('Maintenance', null, 'A shop')"
            :model-value="detail.maintenance.on"
            @update:model-value="setState($event ? 'maintenance' : 'online')"
          />
        </label>
        <label v-if="detail.maintenance.on && !isOffline" class="neo-help block">
          {{ __('What visitors read meanwhile') }}
          <TextInput v-model="typed.message" class="mt-1 w-full" :maxlength="500" @change="saveMessage" />
        </label>
        <p v-if="errors.state" class="neo-error" role="alert">{{ errors.state }}</p>
      </template>
      <div v-if="detail" class="mt-auto flex flex-col gap-3 pt-4">
        <p v-if="state" class="m-0" aria-live="polite">
          <span class="neo-pill" :class="state === 'saved' ? 'neo-pill--success' : 'neo-pill--muted'">
            {{ state === 'saved' ? __('Saved') : __('Saving…') }}
          </span>
        </p>
        <Button v-if="isOffline" variant="solid" theme="gray" size="md" :label="__('Put the shop online')" @click="setState('online')" />
        <Button v-else-if="canVisit" variant="outline" size="md" icon-left="lucide-external-link" :label="__('See the shop')" :href="detail.view_url" />
      </div>
    </template>
  </NeoDrawer>
</template>
