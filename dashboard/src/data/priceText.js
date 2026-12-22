//// Neoffice — added file (no upstream equivalent).
// A price in its field reads as it does everywhere else, to the centime (24.00), and stays exactly as typed while one is writing.
import { computed, reactive, ref } from 'vue'
import { bootValue } from './boot.js'

function currencyDigits(currency) {
  try {
    return new Intl.NumberFormat('en', { style: 'currency', currency }).resolvedOptions().maximumFractionDigits
  } catch {
    return 2
  }
}
const digits = currencyDigits(bootValue('currency', 'CHF'))

// A price finer than the currency's own cent (a screw at 0.125) is shown whole: rounded, it would be a lie.
export function priceText(value, places = digits) {
  if (value === null || value === undefined || value === '' || Number.isNaN(Number(value))) return ''
  const text = Number(value).toFixed(places)
  return Number(text) === Number(value) ? text : String(value)
}

export function usePriceText(model) {
  const typed = ref(null)
  const text = computed({
    get: () => typed.value ?? priceText(model.value),
    set: (value) => {
      typed.value = String(value ?? '')
      const number = Number.parseFloat(typed.value)
      model.value = Number.isNaN(number) ? '' : number
    },
  })
  return reactive({
    text,
    start: () => (typed.value = priceText(model.value)),
    stop: () => (typed.value = null),
  })
}
