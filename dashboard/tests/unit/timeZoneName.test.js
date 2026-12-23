//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { timeZoneName } from '../../src/utils/timeZoneName.js'

test('a time zone is said in the words of its reader', () => {
  assert.equal(timeZoneName('Europe/Zurich', 'en'), 'Central European Time')
  assert.match(timeZoneName('Europe/Zurich', 'fr'), /^heure d.Europe centrale$/)
  assert.equal(timeZoneName('Europe/Zurich', 'de'), 'Mitteleuropäische Zeit')
})

test('a site that names no zone, or one the browser does not know, is not given another', () => {
  assert.equal(timeZoneName('', 'en'), '')
  assert.equal(timeZoneName('Mars/Olympus', 'en'), 'Mars/Olympus')
})
