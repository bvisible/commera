//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { addPeriod, periodsOf, removePeriod, setPeriod } from '../../src/components/settings/pickupTimes.js'

const monday = { weekday: 'Monday', opens: '08:30', closes: '12:00' }

test('a closed day opens with the hours typed last, a second period an hour later', () => {
  assert.deepEqual(addPeriod([], 'Monday'), [{ weekday: 'Monday', opens: '09:00', closes: '18:00' }])
  assert.deepEqual(addPeriod([monday], 'Tuesday').at(-1), { ...monday, weekday: 'Tuesday' })
  assert.deepEqual(periodsOf(addPeriod([monday], 'Monday'), 'Monday')[1], { weekday: 'Monday', opens: '13:00', closes: '17:00' })
})

test('a time is changed or taken away in its own day alone', () => {
  const hours = [monday, { ...monday, weekday: 'Tuesday' }]
  assert.deepEqual(periodsOf(setPeriod(hours, 'Tuesday', 0, { closes: '18:00' }), 'Tuesday')[0].closes, '18:00')
  assert.deepEqual(periodsOf(setPeriod(hours, 'Tuesday', 0, { closes: '18:00' }), 'Monday'), [monday])
  assert.deepEqual(removePeriod(hours, 'Monday', 0), [{ ...monday, weekday: 'Tuesday' }])
})
