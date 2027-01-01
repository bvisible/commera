//// Neoffice — added file (no upstream equivalent).
// Frappe's shared list filter and frappe-ui's pickers write some of their words in English in their code. They are passed
// through the dashboard's own `__` while it is built. To remove, word by word, once upstream translates them.
// The charts name their font (Inter) and write their figures in the browser's way (2,5 k): they take the dashboard's own.

// A label read when it is shown: these modules are evaluated before the dictionary's global `__` is set.
const OPERATORS = `const operatorWords = () => ({
  'Equals': __('Equals', null, 'Filter operator'),
  'Not equals': __('Not equals', null, 'Filter operator'),
  'Like': __('Like', null, 'Filter operator'),
  'Not like': __('Not like', null, 'Filter operator'),
  'In': __('In', null, 'Filter operator'),
  'Not in': __('Not in', null, 'Filter operator'),
  'Is': __('Is', null, 'Filter operator'),
  'Between': __('Between', null, 'Filter operator'),
  'Timespan': __('Timespan', null, 'Filter operator'),
  'Greater than': __('Greater than', null, 'Filter operator'),
  'Less than': __('Less than', null, 'Filter operator'),
  'Greater than or equal to': __('Greater than or equal to', null, 'Filter operator'),
  'Less than or equal to': __('Less than or equal to', null, 'Filter operator'),
});
`

const SELECT_OPTION = ["placeholder: 'Select option',", "placeholder: () => globalThis.__('Select option'),"]

/** The end of a file's path -> what is replaced in it, every time it is there. */
export const SHARED_WORDS = {
  '/components/Filter/Filter.vue': [
    ['label="Filter"', `:label="__('Filter')"`],
    ['tooltip="Clear All Filters"', `:tooltip="__('Clear All Filters')"`],
    ['aria-label="Clear All Filters"', `:aria-label="__('Clear All Filters')"`],
    ['label="Clear All Filters"', `:label="__('Clear All Filters')"`],
    ['"Where" : "And"', `__('Where', null, 'A filter row') : __('And', null, 'A filter row')`],
    ['placeholder="Select field"', `:placeholder="__('Select field')"`],
    ['placeholder="Equals"', `:placeholder="__('Equals', null, 'Filter operator')"`],
    ['aria-label="Remove filter"', `:aria-label="__('Remove filter')"`],
    ['label="Add Filter"', `:label="__('Add Filter')"`],
    ['Empty - Choose a field to filter by', `{{ __('Empty - Choose a field to filter by') }}`],
  ],
  '/components/Filter/MultiSelectInput.vue': [["'Select options'", "__('Select options')"]],
  '/components/Filter/operators.ts': [
    ['const STRING_TYPES =', `${OPERATORS}const STRING_TYPES =`],
    ['  label,\n  value,\n});', '  get label() {\n    return operatorWords()[label] ?? label;\n  },\n  value,\n});'],
  ],
  '/components/Filter/valueControl.ts': [
    ['label: "Set"', "get label() { return __('Set', null, 'A filter value') }"],
    // The spans are Frappe's own words, already in its dictionary.
    ['label: titleCase(v)', 'get label() { return __(titleCase(v)) }'],
    ['label: "Not Set"', "get label() { return __('Not Set', null, 'A filter value') }"],
  ],
  '/components/Select/Select.vue': [SELECT_OPTION, ["emptyText: 'No options',", "emptyText: () => globalThis.__('No options'),"]],
  '/components/Combobox/Combobox.vue': [
    SELECT_OPTION,
    // Without a name of its own, reka-ui's arrow says « Show popup » to a screen reader.
    ['<ComboboxTrigger\n', `<ComboboxTrigger :aria-label="__('Select option')"\n`],
  ],
  // The words of a question that names no button of its own.
  '/utils/dialog.ts': [
    ["|| 'Confirm'", "|| globalThis.__('Confirm')"],
    ["|| 'Cancel'", "|| globalThis.__('Cancel')"],
    ["|| 'Submit'", "|| globalThis.__('Submit')"],
    ["?? 'Delete'", "?? globalThis.__('Delete')"],
    ["label: 'Create',", "label: globalThis.__('Create'),"],
  ],
  // Read by a screen reader only.
  '/components/SettingsDialog/SettingsDialog.vue': [
    ['Manage your settings across the tabs in this dialog.', "{{ __('Manage your settings across the tabs in this dialog.') }}"],
  ],
  '/components/MultiSelect/MultiSelect.vue': [
    SELECT_OPTION,
    ["emptyText: 'No results',", "emptyText: () => globalThis.__('No results'),"],
    ['`${selectedOptions.value.length} selected`', "globalThis.__('{0} selected', [selectedOptions.value.length])"],
    ['`${maxCount} selected`', "globalThis.__('{0} selected', [maxCount])"],
    ['Clear All', "{{ __('Clear All') }}"],
    ['Select All', "{{ __('Select all') }}"],
  ],
  '/charts/measureText.ts': [["'InterVar, Inter, sans-serif'", "'Karla, sans-serif'"]],
  // The site's number format, as every other figure of the dashboard: 2'633 and 2.5 k (`chartFigure`, data/format.js).
  '/charts/format.ts': [
    [
      '  const locale = documentLocale()\n\n  if (shorten) {',
      `  if (globalThis.chartFigure) return globalThis.chartFigure(value, precision ?? (shorten ? 1 : guessPrecision(value)), shorten)
  const locale = documentLocale()

  if (shorten) {`,
    ],
  ],
  '/components/DatePicker/DateTimePicker.vue': [
    ['today-label="Now"', `:today-label="__('Now', null, 'A date picker')"`],
    ['placeholder="Select time"', `:placeholder="__('Select time')"`],
  ],
  // The month and the days come from dayjs, in the locale of `data/dateLocale.js`. The letter is the one of the short name:
  // in Arabic every long name starts with the article.
  '/components/DatePicker/CalendarPanel.vue': [
    [
      "import { months } from './utils'",
      "import { dayjs } from '../../utils/dayjs'\nconst months = Array.from({ length: 12 }, (_, month) => dayjs(new Date(2026, month, 1)).format('MMM'))",
    ],
    ['WEEKDAYS[date.day()]', "date.format('dddd|dd')"],
    [':aria-label="weekday"', `:aria-label="weekday.split('|')[0]"`],
    ['{{ weekday[0].toUpperCase() }}', "{{ weekday.split('|')[1][0].toUpperCase() }}"],
  ],
}

/** The same for a word upstream's own screens write outside their `__`, which reads it as « Neoffice » (`sayNeoffice`). */
const EARLY_DISCOUNT = `
import EarlyDiscountChoice from './EarlyDiscountChoice.vue'
import { collectionHint } from './earlyDiscount'`
const ASKED_PAYMENT = `
import { startingMethod } from './askedPayment'`

export const UPSTREAM_WORDS = {
  // The lists still edited in the desk: the server sends their names as the doctype writes them.
  '/dashboard/src/components/settings/AdvancedSettings.vue': [
    ['{{ table.label }}', '{{ __(table.label) }}'],
    ['{{ table.options }}', '{{ __(table.options) }}'],
  ],
  '/dashboard/src/components/import/steps/SourceStep.vue': [["title: 'ERPNext'", "title: __('ERPNext')"]],
  // A price reads 12.50 and 38.00, as in the list of products: upstream's `money` is in whole francs.
  '/dashboard/src/components/import/steps/ReviewStep.vue': [['import { money } from', 'import { fullMoney as money } from']],
  '/dashboard/src/components/import/steps/ErpnextPickStep.vue': [['import { money } from', 'import { fullMoney as money } from']],
  // An average is no total: 166.50 read CHF 166.
  '/dashboard/src/pages/analytics/Revenue.vue': [
    ['import { compactMoney, count, money } from', 'import { compactMoney, count, exactMoney, money } from'],
    ['money(aov?.value ?? 0)', 'exactMoney(aov?.value ?? 0)'],
  ],
  // While a discount for an early payment runs, the window shows the two amounts, and what it settles leaves nothing due.
  '/dashboard/src/components/order/PaymentDialog.vue': [
    ["paymentMethodsFor } from './fulfilmentView'", `paymentMethodsFor } from './fulfilmentView'${EARLY_DISCOUNT}${ASKED_PAYMENT}`],
    // and it starts on the way the buyer said they would pay
    ["amount: String(due.value), method: 'Cash' }", 'amount: String(due.value), method: startingMethod(props.order) }'],
    [
      '<TextInput v-model="form.amount"',
      '<EarlyDiscountChoice v-model="form.amount" :order="order" :disabled="loading" />\n      <TextInput v-model="form.amount"',
    ],
    [
      "__('Collect {0} now · {1} left', [money(Number(form.amount)), money(due - Number(form.amount))])",
      'collectionHint(order, form.amount, money)',
    ],
  ],
  // « Returned » opens the record of the return, where the journey of the piece is, rather than its stock document.
  '/dashboard/src/pages/OrderDetail.vue': [
    [
      `:key="note.name" :href="erpnextLink('Delivery Note', note.name)"`,
      `:key="note.name" :href="note.record ? erpnextLink('Customer Return', note.record) : erpnextLink('Delivery Note', note.name)"`,
    ],
    ["__('Returned · {0}', [note.name])", "__('Returned · {0}', [note.record || note.name])"],
  ],
  '/dashboard/src/components/order/DeliverDialog.vue': [
    ["orderDueAmount } from './fulfilmentView'", `orderDueAmount } from './fulfilmentView'${EARLY_DISCOUNT}`],
    [
      '<TextInput\n            v-model="amount"',
      '<EarlyDiscountChoice v-model="amount" :order="order" :disabled="loading" />\n          <TextInput\n            v-model="amount"',
    ],
    // Our line while the discount runs, upstream's words otherwise.
    [
      "{{ __('Records {0} · {1} left due',",
      "{{ order.early_discount ? collectionHint(order, amount, money) : __('Records {0} · {1} left due',",
    ],
  ],
}

const PACKAGES = /(?:[\\/]frappe-ui[\\/]|[\\/]frappe[\\/]ui[\\/]|[\\/]@framework[\\/]ui[\\/])/

export function translateWords(code, rules, missed = () => {}) {
  return rules.reduce((text, [from, to]) => {
    if (!text.includes(from)) missed(from)
    return text.replaceAll(from, () => to)
  }, code)
}

export default function sharedWords() {
  return {
    name: 'neoffice-shared-words',
    enforce: 'pre',
    transform(code, id) {
      const words = PACKAGES.test(id) ? SHARED_WORDS : UPSTREAM_WORDS
      const path = id.replaceAll('\\', '/')
      const end = Object.keys(words).find((name) => path.endsWith(name))
      if (!end) return null
      return { code: translateWords(code, words[end], (from) => this.warn(`${end} no longer says ${from}`)), map: null }
    },
  }
}
