//// Neoffice — added file (no upstream equivalent)
// The theme editor speaks the reader's language: the option names it builds from their codes are translated.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { loadTranslations } from '../../src/data/translation.js'
import { sectionSettingToField } from '../../src/utils/sectionSettingToField.js'

test('the options of a select setting are named in the reader’s language', async () => {
  await loadTranslations(async () => ({ json: async () => ({ message: { Side: 'Sur le côté', Bottom: 'En dessous' } }) }))
  const field = sectionSettingToField({ id: 'thumbnail_position', type: 'select', options: ['side', 'bottom'] })
  assert.deepEqual(field.option_labels, { side: 'Sur le côté', bottom: 'En dessous' })
})

test('the help of a setting is shown under it', () => {
  const setting = { id: 'view_choice', type: 'checkbox', label: 'View', info: 'Kept on the device.' }
  assert.equal(sectionSettingToField(setting).description, 'Kept on the device.')
  assert.equal(sectionSettingToField({ id: 'title', type: 'text' }).description, undefined)
})
