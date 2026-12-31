<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Payments, one list for every shop (design board 07c): each line says in which shops and for whom the method
     is offered; « Configure » opens the window at the right (board 07d). The lines stand in the order the buyer reads them in. A shop's admin changes the offering and the rules
     of every method; the keys of a gateway stay the system manager's, so his gateway lines show a state, not a dead switch. -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Skeleton, Switch, toast } from 'frappe-ui'
import Draggable from 'vuedraggable'
import IntegrationLogo from '../integrations/IntegrationLogo.vue'
import NeoPaymentDrawer from '../neo/NeoPaymentDrawer.vue'
import NeoSettingsPane from '../neo/NeoSettingsPane.vue'
import { chosenOrder, loadAllRules, methodRules, saveOrder } from '../../data/methodRules'
import { pickupLocations } from '../../data/pickupLocations'
import { moveOptionRow } from '../../data/optionSizes'
import { __ } from '../../data/translation'
import { getBuyerName, isConnected, isOffered, lacksPickupPlace, putInOrder, sharesName } from '../../utils/neoPaymentState'

const ACCOUNT = 'on_account'

// One line each, so the list reads at a glance; the longer sentence of a method is in its own window.
const SHORT = {
  stripe: __('Card, paid with the order'),
  paypal: __('PayPal account, paid with the order'),
  payrexx: __('Card and TWINT, paid with the order'),
  wallee: __('Card and TWINT, paid with the order'),
  twint: __('Paid with the order'),
  pay_at_pickup: __('Paid on the spot, in cash, by card or by TWINT'),
  transfer_before_shipping: __('The order leaves when the money is there'),
}

const props = defineProps({
  store: { type: Object, required: true },
  active: { type: Boolean, default: false },
})

watch(
  () => props.active,
  (isActive) => {
    if (!isActive) return
    props.store.loadOnce()
    pickupLocations.loadOnce()
  },
  { immediate: true },
)

// Each line's shops and groups, in one read for the whole list.
watch(
  () => props.store.cards.value.some((card) => card.available && !methodRules[card.slug]),
  (isMissing) => isMissing && loadAllRules(),
  { immediate: true },
)

const cards = computed({
  get: () => putInOrder(props.store.cards.value.filter((card) => card.available), chosenOrder.value),
  set: (moved) => saveOrder(moved.map((card) => card.slug)),
})

const buyerName = (card) => getBuyerName(card, methodRules[card.slug])
const hasTwin = (card) => sharesName(card, cards.value, methodRules)

// By the keyboard, the line moves by one and its handle keeps the focus.
const handles = {}
async function shift(index, offset) {
  const { slug } = cards.value[index]
  const moved = moveOptionRow(cards.value, index, index + offset)
  if (moved === cards.value) return
  cards.value = moved
  await nextTick()
  handles[slug]?.$el?.focus()
}

const configuringSlug = ref('')
const turningOn = ref(false)
const isOpen = ref(false)
const configuring = computed(() => cards.value.find((card) => card.slug === configuringSlug.value) ?? null)

function configure(card, turning = false) {
  configuringSlug.value = card.slug
  turningOn.value = turning
  isOpen.value = true
}

// Home leads to one method (`?method=stripe`, `&keys=1` for its keys). Its name is watched, not its card: a card read again
// after a save would open the window again. `useRoute` answers the page behind the settings (App.vue).
const { currentRoute } = useRouter()
const query = computed(() => currentRoute.value.query)
const asked = computed(() => (props.active && cards.value.find((card) => card.slug === query.value.method)?.slug) || '')
watch(
  asked,
  (slug) => {
    const card = cards.value.find((one) => one.slug === slug)
    if (card && (isConnected(card) || !card.read_only)) configure(card, Boolean(query.value.keys) && !card.read_only)
  },
  { immediate: true },
)

async function toggle(card, enabled) {
  if (enabled && card.missing?.length) return configure(card, true)
  const saved = await props.store.save(card.slug, enabled, {})
  if (!saved) return
  if (saved.warning) toast.warning(saved.warning)
  else toast.success(saved.enabled ? __('{0} is on', [saved.label]) : __('{0} is off', [saved.label]))
}

function meta(card) {
  if (!isConnected(card)) {
    return card.read_only ? __('Not connected') : __('Not connected: switching it on opens « Configure »')
  }
  if (lacksPickupPlace(card, pickupLocations.placeCount.value)) return __('No pickup location yet: nobody sees it')
  if (hasTwin(card)) return __('Another method has the same name: the buyer cannot tell them apart')
  const rules = methodRules[card.slug]
  const parts = []
  if (rules?.fee_percent) parts.push(__('Fee {0}%', [rules.fee_percent]))
  if (rules?.minimum_age) parts.push(__('from {0} years', [rules.minimum_age]))
  if (card.slug === ACCOUNT) parts.push(parts.length ? __('never to the public') : __('Never to the public'))
  return parts.length ? parts.join(' · ') : (SHORT[card.slug] ?? __(card.blurb ?? ''))
}

// In which shops, and for whom: nothing ticked is everywhere, and everyone (resellers alone for an invoice).
function where(card) {
  const { shops, customer_groups: groups } = methodRules[card.slug]
  const whom = groups.length ? `${__('For:')} ${groups.join(', ')}` : card.slug === ACCOUNT ? __('Resellers') : __('Everyone')
  return [shops.join(', ') || __('All shops'), whom].join(' · ')
}
</script>

<template>
  <NeoSettingsPane
    :title="__('Payments')"
    :sentence="__('The buyer reads them in this order: drag a line to move it. On each line: in which shops, and for whom.')"
  >
    <!-- A refused read must not read as « this store has no payment method ». -->
    <p v-if="store.loadError.value" class="neo-note">
      {{ __('These could not be loaded.') }}
      <Button :label="__('Try again')" variant="ghost" @click="store.load()" />
    </p>
    <div v-else-if="store.loading.value && !cards.length" class="neo-lines" aria-hidden="true">
      <Skeleton v-for="row in 4" :key="row" class="h-16 w-full rounded-lg" />
    </div>

    <Draggable
      v-else
      v-model="cards"
      item-key="slug"
      class="neo-set"
      role="list"
      handle="[data-drag-handle]"
      ghost-class="opacity-50"
      :animation="150"
    >
      <template #item="{ element: card, index }">
        <div class="neo-set__row" role="listitem">
          <Button
            :ref="(handle) => (handles[card.slug] = handle)"
            data-drag-handle
            class="-ms-2 -me-2 cursor-grab touch-none"
            variant="ghost"
            icon="lucide-grip-vertical"
            :aria-label="__('Move {0}', [buyerName(card)])"
            aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
            @keydown.alt.up.prevent="shift(index, -1)"
            @keydown.alt.down.prevent="shift(index, 1)"
          />
          <IntegrationLogo :slug="card.slug" :label="card.label" :logo="card.logo ?? ''" />
          <div class="neo-set__text">
            <p class="neo-line__name m-0 flex flex-wrap items-center gap-2">
              {{ buyerName(card) }}
              <span v-if="buyerName(card) !== card.label" class="neo-help font-normal">{{ card.label }}</span>
              <span v-if="card.slug === ACCOUNT" class="neo-pill neo-pill--ink">{{ __('B2B only') }}</span>
              <!-- Two words: the whole sentence, in its window, went under the buttons at the end of the line. -->
              <span v-if="card.test_mode && isConnected(card)" class="neo-pill neo-pill--warn">{{ __('Test mode') }}</span>
            </p>
            <p class="neo-line__meta m-0">{{ meta(card) }}</p>
            <p v-if="isConnected(card) && methodRules[card.slug]" class="neo-set__where">{{ where(card) }}</p>
          </div>
          <div class="neo-set__acts">
            <Button v-if="isConnected(card)" variant="outline" theme="gray" size="sm" :label="__('Configure')" @click="configure(card)" />
            <Switch
              v-if="!card.read_only"
              size="sm"
              :aria-label="__('Offer {0} at checkout', [card.label])"
              :model-value="isOffered(card)"
              :disabled="store.loading.value"
              @update:model-value="toggle(card, $event)"
            />
            <span v-else class="neo-pill" :class="isOffered(card) ? 'neo-pill--success' : 'neo-pill--muted'">
              {{ isOffered(card) ? __('Offered', null, 'Payment method') : __('Not offered', null, 'Payment method') }}
            </span>
          </div>
        </div>
      </template>
    </Draggable>

    <p class="neo-note">
      <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>
        {{ __('Nothing ticked:') }} <strong>{{ __('everywhere, for everyone') }}</strong
        >. <strong>{{ __('Paying on an invoice stands apart: never offered to the public, even when nothing is ticked.') }}</strong>
        {{ __('With no group ticked, only resellers see it.') }}
      </span>
    </p>
  </NeoSettingsPane>

  <NeoPaymentDrawer
    v-model:open="isOpen"
    :card="configuring"
    :store="store"
    :turning-on="turningOn"
    :has-twin="Boolean(configuring) && hasTwin(configuring)"
    @toggle="toggle"
  />
</template>
