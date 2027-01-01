<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Loyalty: one screen over ERPNext's Loyalty Program, the one the till and the desk credit with
     (commera_loyalty/program.py). Each field is saved when it is left; the levels are saved together. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Select, Skeleton, Switch, TextInput, toast } from 'frappe-ui'
import { watchDebounced } from '@vueuse/core'
import NeoSettingsPane from '../neo/NeoSettingsPane.vue'
import LoyaltyGauge from '../loyalty/LoyaltyGauge.vue'
import LoyaltyMedal from '../loyalty/LoyaltyMedal.vue'
import EmptyState from '../EmptyState.vue'
import { useAdminRead } from '../../data/api'
import { count, fullMoney, symbolFor } from '../../data/format'
import { errorMessage } from '../../data/errors'
import { asTyped, loyaltyApi, moneyAsTyped, toNumber } from '../../data/neoGiftCards'
import { __ } from '../../data/translation'

const LEVELS_AT_MOST = 6
const POINT_DECIMALS = 4 // 0.3333 point a franc
const NO_METAL = 'var(--ink-gray-5)'
// What a shop without a program is offered to begin with; nothing of it is kept before « Start ».
const FIRST = { worth: 5, valid_months: 24, levels: [{ id: null, name: __('Bronze', null, 'Loyalty level'), from: 0, points: 1 }] }

const props = defineProps({ active: { type: Boolean, default: false } })

const request = useAdminRead('loyalty.get_loyalty_settings', { quiet: true })
const page = ref(null)
const levels = ref([])
let levelsVersion // the program as it was when these levels were read
const worth = ref('')
const months = ref('')
const account = ref('')
const starting = ref(false)
const busy = ref('')

const levelAsTyped = (row) => ({ ...row, from: row.from ? moneyAsTyped(row.from) : '', points: asTyped(row.points) })
const rulesOf = (data) => JSON.stringify((data?.levels ?? []).map(({ id, name, from, points }) => ({ id, name, from, points })))
const typedMonths = () => toNumber(months.value) || 0
// `saved`: the field that was just saved. What is still being written in another one stays as it is.
function show(data, saved = 'start') {
  const isOther = (key) => saved !== 'start' && saved !== key
  const keepsLevels = isOther('levels') && areLevelsChanged.value
  const keepsWorth = isOther('worth') && toNumber(worth.value) !== page.value.worth
  const keepsMonths = isOther('valid_months') && typedMonths() !== page.value.valid_months
  // Kept while somebody else changed them: they stay at the version they were read at, and the server refuses them.
  if (!keepsLevels || rulesOf(data) === rulesOf(page.value)) levelsVersion = data.version
  page.value = data
  const shown = data.program ? data : FIRST
  if (!keepsLevels) levels.value = shown.levels.map(levelAsTyped)
  if (!keepsWorth) worth.value = moneyAsTyped(shown.worth)
  if (!keepsMonths) months.value = shown.valid_months ? asTyped(shown.valid_months) : ''
  account.value = data.account ?? ''
}
watch(() => request.data, (data) => data && show(data), { immediate: true })
// The window keeps its parts: customers and points moved meanwhile are read again on the way back.
watch(() => props.active, (isActive) => isActive && page.value && !starting.value && !areLevelsChanged.value && request.reload())

const isOn = computed(() => Boolean(page.value?.enabled))
const currency = computed(() => symbolFor(page.value?.currency))
const accountOptions = computed(() =>
  (page.value?.accounts ?? []).map((row) => ({ value: row.name, label: [row.account_number, row.account_name].filter(Boolean).join(' · ') })),
)

const sent = computed(() =>
  levels.value.map((row, index) => ({ id: row.id, name: row.name.trim(), from: index ? toNumber(row.from) : 0, points: toNumber(row.points, POINT_DECIMALS) })),
)

// The first thing wrong, said where it is: nothing is sent before the levels read as a ladder.
const levelError = computed(() => {
  for (const [index, row] of sent.value.entries()) {
    if (!row.name) return { index, text: __('Give each level a name.') }
    if (Number.isNaN(row.from)) return { index, text: __('Write from which amount {0} starts.', [row.name]) }
    if (index && row.from <= sent.value[index - 1].from) {
      return { index, text: __('{0} starts above {1}.', [row.name, fullMoney(sent.value[index - 1].from, page.value.currency)]) }
    }
    if (!(row.points > 0)) return { index, text: __('Say how many points {0} gives.', [row.name]) }
  }
  return null
})

// One at a time: with the version it was read at, the server refuses levels that would undo somebody else's.
let sending = Promise.resolve()
function save(key, values) {
  sending = sending.then(async () => {
    busy.value = key
    const sent = { ...values, version: levelsVersion }
    const { data } = await loyaltyApi.attempt('save_loyalty_settings', { values: JSON.stringify(sent) })
    busy.value = ''
    if (data) {
      show(data, key)
      toast.success(__('Saved'))
    }
    return Boolean(data)
  })
  return sending
}

function toggle(enabled) {
  if (page.value.program) return save('enabled', { enabled: enabled ? 1 : 0 })
  starting.value = enabled
}

const worthError = computed(() => (toNumber(worth.value) > 0 ? '' : __('Say what 100 points are worth.')))
const monthsError = computed(() => (months.value.trim() && !(toNumber(months.value) > 0) ? __('Write a number of months, or nothing.') : ''))

const needsAccount = computed(() => accountOptions.value.length > 0 && !page.value.account)
const canStart = computed(() => !levelError.value && !worthError.value && !monthsError.value && (!needsAccount.value || account.value))
async function start() {
  if (!canStart.value) return
  const values = { enabled: 1, worth: toNumber(worth.value), valid_months: typedMonths(), levels: sent.value, account: account.value }
  if (await save('start', values)) starting.value = false
}

const saveWorth = () => page.value.program && !worthError.value && toNumber(worth.value) !== page.value.worth && save('worth', { worth: toNumber(worth.value) })
const saveMonths = () =>
  page.value.program && !monthsError.value && typedMonths() !== page.value.valid_months && save('valid_months', { valid_months: typedMonths() })

const areLevelsChanged = computed(() => JSON.stringify(sent.value) !== rulesOf(page.value))
const saveLevels = () => page.value.program && areLevelsChanged.value && !levelError.value && save('levels', { levels: sent.value })

function addLevel() {
  levels.value.push({ id: null, name: '', from: '', points: '', customers: 0 })
}
async function removeLevel(index) {
  const removed = levels.value.splice(index, 1)[0]
  if (page.value.program && areLevelsChanged.value && !levelError.value && !(await save('levels', { levels: sent.value }))) {
    levels.value.splice(index, 0, removed)
  }
}

// What a buyer reads with these levels, before they are saved.
const preview = ref(null)
watchDebounced(
  sent,
  async (rows) => {
    if (!page.value || levelError.value || rows.length < 2) return (preview.value = null)
    const { data } = await loyaltyApi.attempt('preview_loyalty_gauge', { levels: JSON.stringify(rows) }, { quiet: true })
    preview.value = data
  },
  { debounce: 250, deep: true, immediate: true },
)
const pointsWord = (typed) => (toNumber(typed, POINT_DECIMALS) >= 2 ? __('points') : __('point'))
const medalOf = (index) => page.value?.levels?.[index]?.color ?? preview.value?.standing.levels[index]?.color ?? NO_METAL
</script>

<template>
  <NeoSettingsPane :title="__('Loyalty', null, 'Settings part')" :sentence="__('The points your buyers earn and spend, online and at the till.')">
    <EmptyState v-if="request.error && !page" compact icon="lucide-triangle-alert" :title="__('The loyalty settings could not be read')" :description="errorMessage(request.error)">
      <Button :label="__('Try again')" @click="request.reload()" />
    </EmptyState>
    <div v-else-if="!page" class="flex flex-col gap-4" aria-hidden="true">
      <Skeleton class="h-16 w-full rounded-xl" />
      <Skeleton class="h-72 w-full rounded-xl" />
    </div>

    <div v-else class="neo-set neo-loyalty">
      <label class="neo-set__row">
        <span class="neo-set__text">
          <span class="neo-line__name">{{ __('Loyalty points') }}</span>
          <span class="neo-line__meta">{{ __('Off: nobody earns any, and those already earned stay.') }}</span>
        </span>
        <Switch size="sm" :aria-label="__('Loyalty points')" :model-value="isOn || starting" :disabled="busy === 'enabled'" @update:model-value="toggle" />
      </label>

      <p v-if="!isOn && page.earned_elsewhere" class="neo-note mb-2">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __('The till still gives points with « {0} ». Switched on, the shop gives and takes the same ones.', [page.program]) }}</span>
      </p>

      <template v-if="isOn || starting">
        <div class="neo-set__row">
          <label for="loyalty-worth" class="neo-set__text">
            <span class="neo-line__name">{{ __('100 points are worth') }}</span>
            <span class="neo-line__meta">{{ __('The buyer takes them off in the cart.') }}</span>
            <span v-if="worthError" class="neo-error">{{ worthError }}</span>
          </label>
          <TextInput id="loyalty-worth" v-model="worth" class="neo-short" inputmode="decimal" :disabled="busy === 'worth'" @change="saveWorth">
            <template #prefix><span class="text-ink-gray-6">{{ currency }}</span></template>
          </TextInput>
        </div>

        <div class="neo-set__row">
          <label for="loyalty-months" class="neo-set__text">
            <span class="neo-line__name">{{ __('A point stays valid') }}</span>
            <span class="neo-line__meta">{{ __('Then it goes by itself. Empty: no end.') }}</span>
            <span v-if="monthsError" class="neo-error">{{ monthsError }}</span>
          </label>
          <TextInput id="loyalty-months" v-model="months" class="neo-short" inputmode="numeric" :disabled="busy === 'valid_months'" @change="saveMonths">
            <template #suffix><span class="text-ink-gray-6">{{ __('months') }}</span></template>
          </TextInput>
        </div>

        <div v-if="needsAccount" class="neo-set__row">
          <span class="neo-set__text">
            <span class="neo-line__name">{{ __('Booked on', null, 'An account') }}</span>
            <span class="neo-line__meta">{{ __('The expense account that bears the value of the points used.') }}</span>
          </span>
          <Select v-model="account" class="neo-short neo-short--wide" :options="accountOptions" :placeholder="__('Choose an account')" :aria-label="__('Booked on', null, 'An account')" />
        </div>

        <section class="neo-set__row neo-set__row--stack">
          <div class="flex w-full items-center gap-4">
            <span class="neo-set__text">
              <span class="neo-line__name">{{ __('Levels', null, 'Loyalty levels') }}</span>
              <span class="neo-line__meta">{{ __('Every purchase of a customer counts. They go up by themselves.') }}</span>
            </span>
            <Button v-if="levels.length < LEVELS_AT_MOST" variant="subtle" size="md" icon-left="lucide-plus" :label="__('Add')" @click="addLevel" />
          </div>

          <div class="neo-levels" role="table" :aria-label="__('Levels', null, 'Loyalty levels')">
            <div class="neo-levels__row neo-levels__head" role="row">
              <span role="columnheader">{{ __('Level', null, 'Loyalty level') }}</span>
              <span role="columnheader">{{ __('From', null, 'The amount a loyalty level starts at') }}</span>
              <span role="columnheader">{{ __('{0} gives', [fullMoney(1, page.currency)]) }}</span>
              <span role="columnheader" class="text-end">{{ __('Customers') }}</span>
              <span role="columnheader"><span class="sr-only">{{ __('Remove') }}</span></span>
            </div>
            <div v-for="(level, index) in levels" :key="level.id ?? `new-${index}`" class="neo-levels__row" role="row">
              <span role="cell" class="neo-levels__name">
                <LoyaltyMedal :color="medalOf(index)" />
                <TextInput v-model="level.name" class="min-w-0 flex-1" :aria-label="__('Name of the level')" :disabled="busy === 'levels'" @change="saveLevels" />
              </span>
              <span role="cell">
                <span v-if="!index" class="ps-3 text-ink-gray-7">{{ __('1st purchase') }}</span>
                <TextInput v-else v-model="level.from" inputmode="decimal" :aria-label="__('{0} starts at', [level.name])" :disabled="busy === 'levels'" @change="saveLevels">
                  <template #prefix><span class="text-ink-gray-6">{{ currency }}</span></template>
                </TextInput>
              </span>
              <span role="cell">
                <TextInput v-model="level.points" inputmode="decimal" :aria-label="__('Points {0} gives', [level.name])" :disabled="busy === 'levels'" @change="saveLevels">
                  <template #suffix><span class="text-ink-gray-6">{{ pointsWord(level.points) }}</span></template>
                </TextInput>
              </span>
              <span role="cell" class="text-end tabular-nums">{{ count(level.customers) }}</span>
              <span role="cell" class="text-end">
                <Button v-if="index" variant="ghost" size="md" icon="lucide-x" :label="__('Remove {0}', [level.name])" @click="removeLevel(index)" />
              </span>
            </div>
          </div>
          <p v-if="levelError" class="neo-error" role="alert">{{ levelError.text }}</p>
        </section>

        <div v-if="starting" class="neo-set__row justify-end">
          <Button variant="outline" size="md" :label="__('Cancel')" @click="starting = false" />
          <Button variant="solid" theme="gray" size="md" :label="__('Start the points')" :loading="busy === 'start'" :disabled="!canStart" @click="start" />
        </div>
      </template>

      <template v-if="isOn">
        <section v-if="levels.length > 1" class="neo-set__row neo-set__row--stack">
          <label class="flex w-full items-center gap-4">
            <span class="neo-set__text">
              <span class="neo-line__name">{{ __('Show the gauge to the buyer') }}</span>
              <span class="neo-line__meta">{{ __('In their account, in the cart and after the order.') }}</span>
            </span>
            <Switch size="sm" :aria-label="__('Show the gauge to the buyer')" :model-value="page.show_gauge" :disabled="busy === 'show_gauge'" @update:model-value="save('show_gauge', { show_gauge: $event ? 1 : 0 })" />
          </label>
          <div v-if="page.show_gauge && preview" class="neo-preview w-full">
            <p class="neo-help m-0 mb-4">{{ __('What a customer who bought for {0} sees', [preview.spent]) }}</p>
            <LoyaltyGauge :standing="preview.standing" />
          </div>
        </section>

        <label class="neo-set__row">
          <span class="neo-set__text">
            <span class="neo-line__name">{{ __('Show visitors what they would earn') }}</span>
            <span class="neo-line__meta">{{ __('« Earn 24 points », on the product and in the cart.') }}</span>
          </span>
          <Switch size="sm" :aria-label="__('Show visitors what they would earn')" :model-value="page.show_to_guests" :disabled="busy === 'show_to_guests'" @update:model-value="save('show_to_guests', { show_to_guests: $event ? 1 : 0 })" />
        </label>
      </template>
    </div>
  </NeoSettingsPane>
</template>
