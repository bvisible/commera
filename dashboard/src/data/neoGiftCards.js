//// Neoffice — added file (no upstream equivalent): ERPNext's Gift Card, the only one in service. Upstream's own engine, and the
//// giftCards.js and GiftCards.vue that show it, are off.
// What the gift card screens share: one caller, the words of a card.
import { ref } from 'vue'
import { watchDebounced } from '@vueuse/core'
import { createAdminCaller } from './adminCaller'
import { bootValue } from './boot'
import { bareMoney, formatter, longDate } from './format'
import { __ } from './translation'
import { readMarks, readNumber } from './typedNumber'

export const cardsApi = createAdminCaller('gift_cards.')
export const loyaltyApi = createAdminCaller('loyalty.')

// How the ERP writes a day (DD.MM.YYYY), for the fields one picks a day in.
export const DAY_FORMAT = bootValue('date_format', 'yyyy-mm-dd').toUpperCase()

// What a field holds, written and read back in the number format of the site (typedNumber.js). NaN for what is no number.
const marks = readMarks((value, digits) => formatter.number(value, digits))
export const toNumber = (typed, decimals = 2) => readNumber(typed, { group: marks.group, decimals })
export const asTyped = (value) => String(value).replace('.', marks.decimal)
// A format without decimals drops them (24.50 is « 25 »): such an amount is written as it is.
export const moneyAsTyped = (amount) => (toNumber(bareMoney(amount)) === amount ? bareMoney(amount) : asTyped(amount))

// Raised by whatever changes a card, so the list behind the window reads itself again.
export const cardsVersion = ref(0)
export const cardsChanged = () => (cardsVersion.value += 1)

export const CARD_STATES = {
  new: { label: __('New', null, 'A gift card nobody used yet'), pill: 'success' },
  started: { label: __('Partly used', null, 'A gift card'), pill: 'info' },
  used: { label: __('Used', null, 'A gift card'), pill: 'muted' },
  expired: { label: __('Expired', null, 'A gift card'), pill: 'warn' },
  off: { label: __('Switched off', null, 'A gift card'), pill: 'danger' },
  taken_back: { label: __('Taken back', null, 'A gift card, with the sale that was cancelled'), pill: 'danger' },
}

export const CARD_SOURCES = {
  shop: __('Online', null, 'Where a gift card comes from'),
  till: __('Till', null, 'Where a gift card comes from'),
  given: __('Given', null, 'Where a gift card comes from'),
  imported: __('Imported', null, 'Where a gift card comes from'),
}

// « Online · 22 Dec 2026 »; the date alone for a card nothing says the origin of.
export const cardOrigin = (card) => [CARD_SOURCES[card.source], longDate(card.date)].filter(Boolean).join(' · ')

export const cardState = (key) => CARD_STATES[key] ?? CARD_STATES.new

// What the bar of a balance fills, in percent: a card with nothing left keeps an empty one.
export const cardShare = (card) => (card.value ? Math.min(100, Math.round((card.balance / card.value) * 100)) : 0)

export const CARD_MODELS = {
  Ribbon: __('Ribbon', null, 'Drawing of a gift card'),
  Waves: __('Waves', null, 'Drawing of a gift card'),
  Confetti: __('Party', null, 'Drawing of a gift card'),
  Photo: __('Your photo', null, 'Drawing of a gift card'),
}

// The card as the server draws it with these choices, `null` for none. What came last is what shows.
export function useCardPreview(choices) {
  const card = ref(null)
  let turn = 0
  watchDebounced(
    choices,
    async (asked) => {
      if (!asked) return
      const mine = (turn += 1)
      const { data } = await cardsApi.attempt('draw_gift_card_preview', asked, { quiet: true })
      if (data && mine === turn) card.value = data
    },
    { debounce: 80, immediate: true },
  )
  return card
}

// The lines of a file that are left out, as a sheet the merchant corrects and sends again.
export function correctionsFile(rows) {
  const quoted = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`
  const titles = [__('Code'), __('Amount'), __('Valid until', null, 'Gift card'), __('Email'), __('Line', null, 'A line of a file'), __('To correct')]
  const lines = rows.map((row) => [row.code, row.amount || '', row.valid_upto, row.email, row.row, row.error])
  return `\ufeff${[titles, ...lines].map((line) => line.map(quoted).join(';')).join('\r\n')}`
}

export function downloadCorrections(rows) {
  const url = URL.createObjectURL(new Blob([correctionsFile(rows)], { type: 'text/csv;charset=utf-8' }))
  const link = Object.assign(document.createElement('a'), { href: url, download: `${__('gift-cards-to-correct')}.csv` })
  link.click()
  URL.revokeObjectURL(url)
}
