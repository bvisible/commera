//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import test from 'node:test'
import { sayNeoffice, withMeanings } from '../../src/data/neofficeWords.js'
import { createTranslator } from '../../src/data/translation.js'

const FRENCH = {
  Open: 'Ouvert',
  'Open:Button': 'Ouvrir',
  'Open:Access to the catalogues': 'Libre',
  Change: 'Rendu',
  'Change:Edit a choice': 'Modifier',
  'Clear:A selection': 'Effacer',
  Free: 'Libre',
  Save: 'Enregistrer',
  '{0} items:Lines of a quote': '{0} articles',
}
const __ = withMeanings(createTranslator(FRENCH))

test('a word another app owns reads as this dashboard means it', () => {
  assert.equal(__('Open'), 'Ouvrir')
  assert.equal(__('Change'), 'Modifier')
  assert.equal(__('Clear'), 'Effacer')
  assert.equal(__('{0} items', [3]), '3 articles')
})

test('a meaning said on the screen wins', () => {
  assert.equal(__('Open', null, 'Access to the catalogues'), 'Libre')
})

test('a meaning with no translation, and any other word, read as before', () => {
  assert.equal(__('Free'), 'Libre')
  assert.equal(__('Save'), 'Enregistrer')
  assert.equal(__(undefined), undefined)
})

test('the merchant never reads the name of the ERP upstream is built on', () => {
  assert.equal(sayNeoffice('Open in ERPNext'), 'Open in Neoffice')
  assert.equal(sayNeoffice("Tous les articles d'ERPNext, ceux qu’ERPNext vend"), 'Tous les articles de Neoffice, ceux que Neoffice vend')
  assert.equal(__('Importing your ERPNext items'), 'Importing your Neoffice items')
  assert.equal(__(undefined), undefined)
})
