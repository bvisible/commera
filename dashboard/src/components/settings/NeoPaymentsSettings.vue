<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Payments, one list for every shop (design board 07c): each line says in which shops and for whom the method
     is offered; « Configure » opens the window at the right (board 07d). A shop's admin changes the offering and the rules
     of every method; the keys of a gateway stay the system manager's, so his gateway lines show a state, not a dead switch. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, Skeleton, Switch, toast } from 'frappe-ui'
import NeoBanner from '../neo/NeoBanner.vue'
import NeoPaymentDrawer from '../neo/NeoPaymentDrawer.vue'
import { loadAllRules, methodRules } from '../../data/methodRules'
import { __ } from '../../data/translation'

const ACCOUNT = 'on_account'
const OFFLINE = [ACCOUNT, 'transfer_before_shipping']

// One line each, so the list reads at a glance; the longer sentence of a method is in its own window.
const SHORT = {
  stripe: __('Card, paid with the order'),
  paypal: __('PayPal account, paid with the order'),
  payrexx: __('Card and TWINT, paid with the order'),
  wallee: __('Card and TWINT, paid with the order'),
  twint: __('Paid with the order'),
  transfer_before_shipping: __('The order leaves when the money is there'),
}

const props = defineProps({
  store: { type: Object, required: true },
  active: { type: Boolean, default: false },
})

watch(() => props.active, (isActive) => isActive && props.store.loadOnce(), { immediate: true })

// Each line's shops and groups, in one read for the whole list.
watch(
  () => props.store.cards.value.some((card) => card.available && !methodRules[card.slug]),
  (isMissing) => isMissing && loadAllRules(),
  { immediate: true },
)

const cards = computed(() => props.store.cards.value.filter((card) => card.available))
const figures = computed(() => [
  { value: cards.value.filter((card) => card.enabled).length, label: __('Offered', null, 'Payment methods figure') },
  { value: cards.value.length, label: __('Methods', null, 'Payment methods figure') },
])

const configuringSlug = ref('')
const turningOn = ref(false)
const isOpen = ref(false)
const configuring = computed(() => cards.value.find((card) => card.slug === configuringSlug.value) ?? null)

function configure(card, turning = false) {
  configuringSlug.value = card.slug
  turningOn.value = turning
  isOpen.value = true
}

async function toggle(card, enabled) {
  if (enabled && card.missing?.length) return configure(card, true)
  const saved = await props.store.save(card.slug, enabled, {})
  if (!saved) return
  if (saved.warning) toast.warning(saved.warning)
  else toast.success(saved.enabled ? __('{0} is on', [saved.label]) : __('{0} is off', [saved.label]))
}

function initials(card) {
  return card.slug === 'paypal' ? 'PP' : card.label.slice(0, 1).toUpperCase()
}

function meta(card) {
  if (card.missing?.length) {
    return card.read_only ? __('Not connected') : __('Not connected: switching it on opens « Configure »')
  }
  const rules = methodRules[card.slug]
  const parts = []
  if (rules?.fee_percent) parts.push(__('Fee {0}%', [rules.fee_percent]))
  if (rules?.minimum_age) parts.push(__('from {0} years', [rules.minimum_age]))
  if (card.slug === ACCOUNT) parts.push(parts.length ? __('never to the public') : __('Never to the public'))
  return parts.length ? parts.join(' · ') : (SHORT[card.slug] ?? __(card.blurb ?? ''))
}

const isConnected = (card) => !card.missing?.length
const isHighlighted = (card) => card.slug === ACCOUNT && card.enabled
</script>

<template>
  <div class="flex flex-col gap-4">
    <NeoBanner
      :title="__('Payments')"
      :sentence="__('One list for all the shops. On each line: in which shops, and for whom.')"
      :figures="figures"
    />

    <!-- A refused read must not read as « this store has no payment method ». -->
    <p v-if="store.loadError.value" class="neo-note">
      {{ __('These could not be loaded.') }}
      <Button :label="__('Try again')" variant="ghost" @click="store.load()" />
    </p>
    <div v-else-if="store.loading.value && !cards.length" class="neo-lines" aria-hidden="true">
      <Skeleton v-for="row in 4" :key="row" class="h-16 w-full rounded-lg" />
    </div>

    <div v-else class="neo-lines" role="list">
      <div class="neo-lines__head neo-grid neo-eyebrow">
        <span>{{ __('Payment method', null, 'Shop settings') }}</span>
        <span>{{ __('Shops') }}</span>
        <span>{{ __('Customer groups') }}</span>
        <span class="text-end">{{ __('Offered', null, 'Payment method') }}</span>
      </div>
      <div
        v-for="card in cards"
        :key="card.slug"
        class="neo-line neo-grid"
        :class="{ 'neo-line--accent': isHighlighted(card) }"
        role="listitem"
      >
        <div class="flex min-w-0 items-center gap-3">
          <span class="neo-line__mark" aria-hidden="true">
            <span v-if="OFFLINE.includes(card.slug)" class="lucide-wallet size-5" />
            <template v-else>{{ initials(card) }}</template>
          </span>
          <div class="min-w-0">
            <p class="neo-line__name m-0 flex flex-wrap items-center gap-2">
              {{ card.label }}
              <span v-if="card.slug === ACCOUNT" class="neo-pill neo-pill--ink">{{ __('B2B only') }}</span>
            </p>
            <p class="neo-line__meta m-0">{{ meta(card) }}</p>
          </div>
        </div>

        <div class="neo-cell--where flex min-w-0 flex-wrap items-center gap-1.5" :class="{ 'neo-cell--empty': !isConnected(card) }" :data-label="__('Shops')">
          <span v-if="!isConnected(card) || !methodRules[card.slug]" class="neo-line__quiet">—</span>
          <span v-else-if="!methodRules[card.slug].shops.length" class="neo-line__quiet">{{ __('All shops') }}</span>
          <template v-else>
            <span v-for="shop in methodRules[card.slug].shops" :key="shop" class="neo-tag">{{ shop }}</span>
          </template>
        </div>

        <div class="neo-cell--where flex min-w-0 flex-wrap items-center gap-1.5" :class="{ 'neo-cell--empty': !isConnected(card) }" :data-label="__('Customer groups')">
          <span v-if="!isConnected(card) || !methodRules[card.slug]" class="neo-line__quiet">—</span>
          <span v-else-if="!methodRules[card.slug].customer_groups.length" class="neo-line__quiet">
            {{ card.slug === ACCOUNT ? __('Resellers') : __('Everyone') }}
          </span>
          <template v-else>
            <span v-for="group in methodRules[card.slug].customer_groups" :key="group" class="neo-tag">{{ group }}</span>
          </template>
        </div>

        <div class="flex items-center justify-end gap-3">
          <Button v-if="isConnected(card)" variant="outline" theme="gray" size="sm" :label="__('Configure')" @click="configure(card)" />
          <Switch
            v-if="!card.read_only"
            class="neo-switch"
            size="sm"
            :aria-label="__('Offer {0} at checkout', [card.label])"
            :model-value="card.enabled"
            :disabled="store.loading.value"
            @update:model-value="toggle(card, $event)"
          />
          <span v-else class="neo-pill" :class="card.enabled ? 'neo-pill--success' : 'neo-pill--muted'">
            {{ card.enabled ? __('Offered', null, 'Payment method') : __('Not offered', null, 'Payment method') }}
          </span>
        </div>
      </div>
    </div>

    <p class="neo-note">
      <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>
        {{ __('Nothing ticked:') }} <strong>{{ __('everywhere, for everyone') }}</strong
        >. <strong>{{ __('Paying on an invoice stands apart: never offered to the public, even when nothing is ticked.') }}</strong>
        {{ __('With no group ticked, only resellers see it.') }}
      </span>
    </p>

    <NeoPaymentDrawer
      v-model:open="isOpen"
      :card="configuring"
      :store="store"
      :turning-on="turningOn"
      @toggle="toggle"
    />
  </div>
</template>
