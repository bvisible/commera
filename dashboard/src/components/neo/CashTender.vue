<!-- //// Neoffice — added file (no upstream equivalent). The cash a buyer hands over: what was received, what goes back,
     the notes and the coins to tap (design system readme §6.27; the till's is POS Next's CashTender.vue). In centimes. -->
<script setup>
import { computed, ref, useId, watch } from 'vue'
import { __ } from '../../data/translation'
import {
  COINS,
  NOTES,
  PAD_KEYS,
  changeOf,
  nameOfPiece,
  pressKey,
  quickAmounts,
  readAmount,
  writeAmount,
  writePieces,
} from './cashTender'

const props = defineProps({
  due: { type: Number, required: true },
  currency: { type: String, default: 'CHF' },
  disabled: { type: Boolean, default: false },
})
const received = defineModel('received', { type: Number, required: true })
const emit = defineEmits(['enter'])

// The choice belongs to the device: a tablet at the counter, a mouse in the office.
const ENTRY_KEY = 'commera_cash_entry'
const fieldId = useId()
const field = ref(null)
const taps = ref({})
const typed = ref(null)
const entry = ref(readEntry())

// The tray holds Swiss notes and coins: an order in another currency is typed.
const hasTray = computed(() => props.currency === 'CHF')
const isPad = computed(() => !hasTray.value || entry.value === 'pad')
const isEnough = computed(() => received.value >= props.due)
const shown = computed(() => typed.value ?? writeAmount(received.value))
const quick = computed(() => quickAmounts(props.due, { withNotes: isPad.value }))

function readEntry() {
  try {
    return localStorage.getItem(ENTRY_KEY) === 'pad' ? 'pad' : 'notes'
  } catch {
    return 'notes'
  }
}

function switchEntry() {
  entry.value = entry.value === 'pad' ? 'notes' : 'pad'
  typed.value = null
  try {
    localStorage.setItem(ENTRY_KEY, entry.value)
  } catch {
    // Kept for this visit only.
  }
}

function set(cents, { text = null, pieces = {} } = {}) {
  typed.value = text
  taps.value = pieces
  received.value = cents
}

function tap(kind) {
  // A finger on the tray closes the tablet's keyboard, which would cover it.
  if (window.matchMedia?.('(pointer: coarse), (any-pointer: coarse)').matches) field.value?.blur()
  // The block opens on the exact amount: the first piece replaces it, the next ones add up.
  const before = Object.keys(taps.value).length ? received.value : 0
  set(before + kind, { pieces: { ...taps.value, [kind]: (taps.value[kind] || 0) + 1 } })
}

function press(key) {
  const text = pressKey(typed.value ?? '', key)
  set(readAmount(text), { text })
}

watch(() => props.due, (due) => set(due), { immediate: true })
</script>

<template>
  <div class="neo-cash">
    <div>
      <div class="neo-cash__label">
        <label :for="fieldId">{{ __('Amount received', null, 'Cash') }}</label>
        <button type="button" class="neo-cash__clear" :disabled="disabled" @click="set(0, { text: '' })">
          {{ __('Clear', null, 'Cash') }}
        </button>
      </div>
      <div class="neo-cash__field">
        <input
          :id="fieldId"
          ref="field"
          :value="shown"
          :inputmode="isPad && hasTray ? 'none' : 'decimal'"
          autocomplete="off"
          :disabled="disabled"
          @focus="$event.target.select()"
          @input="set(readAmount($event.target.value), { text: $event.target.value })"
          @blur="typed = null"
          @keydown.enter.prevent="isEnough && emit('enter')"
        />
        <span aria-hidden="true">{{ currency }}</span>
      </div>
      <p v-if="writePieces(taps)" class="neo-cash__made">{{ writePieces(taps) }}</p>
    </div>

    <div class="neo-cash__quick">
      <button
        v-for="(cents, index) in quick"
        :key="cents"
        type="button"
        :aria-pressed="cents === received"
        :disabled="disabled"
        @click="set(cents)"
      >
        {{ index ? writeAmount(cents) : __('Exact amount', null, 'Cash') }}
      </button>
    </div>

    <div class="neo-cash__well" aria-live="polite">
      <p class="neo-cash__sum">
        <b>{{ __('To give back', null, 'Cash') }}</b>
        <span>{{ isEnough ? writeAmount(changeOf(received, due)) : '–' }}</span>
      </p>
      <p v-if="!isEnough" class="neo-cash__below">{{ __('The amount received is below what is owed.', null, 'Cash') }}</p>
    </div>

    <template v-if="hasTray">
      <div v-if="!isPad" class="neo-cash__tray">
        <div v-for="[name, pieces, kind] in [[__('Notes', null, 'Cash'), NOTES, 'note'], [__('Coins', null, 'Cash'), COINS, 'coin']]" :key="kind">
          <p class="neo-cash__kind">{{ name }}</p>
          <div class="neo-cash__pieces" role="group" :aria-label="name">
            <button
              v-for="cents in pieces"
              :key="cents"
              type="button"
              class="neo-cash__piece"
              :class="`neo-cash__piece--${kind}`"
              :disabled="disabled"
              @click="tap(cents)"
            >
              {{ nameOfPiece(cents) }}<span v-if="taps[cents]" class="neo-cash__count">×{{ taps[cents] }}</span>
            </button>
          </div>
        </div>
      </div>
      <div v-else class="neo-cash__pad">
        <button
          v-for="key in PAD_KEYS"
          :key="key"
          type="button"
          class="neo-cash__key"
          :aria-label="key === 'back' ? __('Delete the last digit', null, 'Cash') : undefined"
          :disabled="disabled"
          @mousedown.prevent
          @click="press(key)"
        >
          <span v-if="key === 'back'" class="lucide-delete size-5" aria-hidden="true" />
          <template v-else>{{ key }}</template>
        </button>
      </div>
      <button type="button" class="neo-cash__switch" @click="switchEntry">
        {{ isPad ? __('Notes and coins', null, 'Cash') : __('Keypad', null, 'Cash') }}
      </button>
    </template>
  </div>
</template>
