//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'
import dayjs from 'dayjs'
import 'dayjs/locale/ar-kw.js'
import 'dayjs/locale/de.js'
import 'dayjs/locale/fr.js'
import sharedWords, { SHARED_WORDS, UPSTREAM_WORDS, translateWords } from '../../sharedWords.js'

const ROOTS = ['../../node_modules/@framework/ui/src', '../../node_modules/frappe-ui/src'].map((path) => new URL(path, import.meta.url))

function read(end) {
  const file = ROOTS.map((root) => new URL(`${root.href}${end}`)).find((url) => existsSync(url))
  return file && readFileSync(file, 'utf8')
}

for (const [end, rules] of Object.entries(SHARED_WORDS)) {
  test(`every English word replaced in ${end} is still there`, (t) => {
    const code = read(end)
    if (!code) return t.skip('the shared packages are not installed here')
    const missed = []
    const translated = translateWords(code, rules, (from) => missed.push(from))
    assert.deepEqual(missed, [])
    assert.notEqual(translated, code)
  })
}

for (const [end, rules] of Object.entries(UPSTREAM_WORDS)) {
  test(`every text replaced in ${end} is still there`, () => {
    const missed = []
    translateWords(readFileSync(new URL(`../..${end.replace('/dashboard', '')}`, import.meta.url), 'utf8'), rules, (from) => missed.push(from))
    assert.deepEqual(missed, [])
  })
}

test('the lists still kept in the desk are named in the reader’s language', () => {
  const end = '/dashboard/src/components/settings/AdvancedSettings.vue'
  const source = readFileSync(new URL('../../src/components/settings/AdvancedSettings.vue', import.meta.url), 'utf8')
  const code = sharedWords().transform.call({ warn() {} }, source, `/x${end}`)?.code ?? source
  assert.deepEqual(code.match(/\{\{ [^}]*table\.\w+[^}]* \}\}/g), ['{{ __(table.label) }}', '{{ __(table.options) }}'])
})

test('a choice of several says all its words in the reader’s language', (t) => {
  const end = '/components/MultiSelect/MultiSelect.vue'
  const source = read(end)
  if (!source) return t.skip('the shared packages are not installed here')
  const code = translateWords(source, SHARED_WORDS[end])
  assert.deepEqual(code.match(/^\s*(Select|Clear) All$/gm), null)
  assert.doesNotMatch(code, /'No results',|\} selected`/)
  for (const words of ['Select all', 'Clear All', 'No results', '{0} selected']) assert.ok(code.includes(`__('${words}'`), words)
})

test('the first card of the import is named Neoffice, never ERPNext', () => {
  const url = new URL('../../src/components/import/steps/SourceStep.vue', import.meta.url)
  const missed = []
  const built = sharedWords().transform.call({ warn: (line) => missed.push(line) }, readFileSync(url, 'utf8'), '/x/dashboard/src/components/import/steps/SourceStep.vue')
  assert.deepEqual(missed, [])
  assert.match(built.code, /title: __\('ERPNext'\)/)
  assert.doesNotMatch(built.code, /title: 'ERPNext'/)
})

test('an operator keeps its value and says its label in the reader’s language', () => {
  const [head, label] = SHARED_WORDS['/components/Filter/operators.ts']
  const source = 'const STRING_TYPES = [];\nconst op = (value, label) => ({\n  label,\n  value,\n});\nreturn op("like", "Like");'
  const make = new Function('__', translateWords(source, [head, label]))
  const option = make((word, _values, context) => `${word}/${context}`)
  assert.equal(option.value, 'like')
  assert.equal(option.label, 'Like/Filter operator')
})

// The calendar's month and the head of its columns, drawn by the code its rules put there.
const CALENDAR = SHARED_WORDS['/components/DatePicker/CalendarPanel.vue']
const DRAWN = {
  en: ['Dec', 'M T W T F S S'],
  fr: ['déc.', 'L M M J V S D'],
  de: ['Dez.', 'M D M D F S S'],
  'ar-kw': ['دجنبر', 'ن ث ر خ ج س ح'],
}
for (const [locale, [month, days]] of Object.entries(DRAWN)) {
  test(`a calendar writes its month and its days in ${locale}`, () => {
    const [importLine, dayOf, , letterOf] = CALENDAR.map(([, to]) => to)
    const months = new Function('dayjs', `${importLine.split('\n').slice(1).join('\n')}; return months`)
    const weekday = new Function('date', `return ${dayOf}`)
    const letter = new Function('weekday', `return ${letterOf.replace(/^\{\{|\}\}$/g, '')}`)
    const before = dayjs.locale()
    dayjs.locale(locale)
    const monday = dayjs('2026-12-21')
    const week = Array.from({ length: 7 }, (_, day) => letter(weekday(monday.add(day, 'day'))))
    const names = months(dayjs)
    dayjs.locale(before)
    assert.equal(names[11], month)
    assert.equal(week.join(' '), days)
  })
}
