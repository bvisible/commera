//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { loadComponent, mount } from '../helpers/mountVue.js'

function mountControl(value) {
  const seen = { format: '', typed: [], settled: [] }
  let picker
  const DateTimePicker = {
    props: ['modelValue', 'format', 'placeholder', 'disabled'],
    emits: ['update:modelValue', 'update:open'],
    setup(props, { emit }) {
      picker = emit
      return () => {
        seen.format = props.format
        return Vue.h('input')
      }
    },
  }
  const Control = loadComponent('components/settings/SettingsDateTimeControl', {
    DateTimePicker, DAY_FORMAT: 'DD.MM.YYYY', __: (text) => text,
  })
  const model = Vue.ref(value)
  mount({
    render: () =>
      Vue.h(Control, {
        modelValue: model.value,
        'onUpdate:modelValue': (next) => { model.value = next; seen.typed.push(next) },
        onChange: (next) => seen.settled.push(next),
      }),
  })
  return { seen, emit: (...args) => picker(...args) }
}

test('a day picked without an hour is kept, and shown, as a day', async () => {
  const { seen, emit } = mountControl('')
  emit('update:open', true)
  emit('update:modelValue', '2026-12-24 00:00:00')
  await Vue.nextTick()
  assert.equal(seen.format, 'DD.MM.YYYY, HH:mm', 'open, the hour can be typed')
  assert.deepEqual(seen.settled, [], 'nothing is settled while the calendar is open')

  emit('update:open', false)
  await Vue.nextTick()
  assert.deepEqual(seen.settled, ['2026-12-24'])
  assert.equal(seen.format, 'DD.MM.YYYY')
})

test('an hour is kept, and a date typed with the calendar closed is settled at once', async () => {
  const { seen, emit } = mountControl('2026-12-24')
  emit('update:modelValue', '2026-12-24 18:00:00')
  await Vue.nextTick()
  assert.deepEqual(seen.settled, ['2026-12-24 18:00:00'])
  assert.equal(seen.format, 'DD.MM.YYYY, HH:mm')
})

test('an emptied field is settled as empty', () => {
  const { seen, emit } = mountControl('2026-12-24')
  emit('update:modelValue', '')
  assert.deepEqual(seen.settled, [''])
})
