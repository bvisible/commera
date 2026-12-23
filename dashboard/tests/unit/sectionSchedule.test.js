//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { sectionSchedule, timeInZone } from '../../src/utils/sectionSchedule.js'

const BAR = { settings: [{ id: 'text', type: 'text' }, { id: 'shows_from', type: 'datetime' }, { id: 'shows_until', type: 'datetime' }] }
const at = (now, shows_from, shows_until) => sectionSchedule(BAR, { settings: { shows_from, shows_until } }, now)

test('a section with no date says nothing', () => {
  assert.equal(at('2026-12-24 10:00:00', '', ''), null)
  assert.equal(sectionSchedule(BAR, { settings: {} }, '2026-12-24 10:00:00'), null)
  assert.equal(sectionSchedule({ settings: [] }, { settings: { shows_from: '2030-01-01' } }, '2026-12-24 10:00:00'), null)
})

test('it is planned until its first moment, then showing', () => {
  assert.equal(at('2026-12-23 23:59:59', '2026-12-24', ''), 'planned')
  assert.equal(at('2026-12-24 00:00:00', '2026-12-24', ''), 'showing')
  assert.equal(at('2026-12-24 17:59:59', '2026-12-24 18:00:00', ''), 'planned')
  assert.equal(at('2026-12-24 18:00:00', '2026-12-24 18:00:00', ''), 'showing')
})

test('a last day without an hour lasts until its evening, with an hour until that hour', () => {
  assert.equal(at('2026-12-24 23:59:59', '', '2026-12-24'), 'showing')
  assert.equal(at('2026-12-25 00:00:00', '', '2026-12-24'), 'ended')
  assert.equal(at('2026-12-24 17:59:59', '', '2026-12-24 18:00:00'), 'showing')
  assert.equal(at('2026-12-24 18:00:00', '', '2026-12-24 18:00:00'), 'ended')
})

test('the clock is the one of the store', () => {
  const moment = new Date('2026-12-24T23:30:00Z')
  assert.equal(timeInZone('Europe/Zurich', moment), '2026-12-25 00:30:00')
  assert.equal(timeInZone('Asia/Kolkata', moment), '2026-12-25 05:00:00')
})
