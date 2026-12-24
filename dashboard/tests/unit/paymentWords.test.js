//// Neoffice — added file (no upstream equivalent): the way a customer pays is said in the language of the merchant.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { factsOf } from '../../src/components/customer/customerView.js'
import { loadTranslations } from '../../src/data/translation.js'

test('the file of a customer names how they usually pay in the language of the merchant', async () => {
  const french = { 'Transfer Before Shipping': 'Virement avant expédition' }
  await loadTranslations(async () => ({ json: async () => ({ message: french }) }))

  const facts = factsOf({ payment_mode: 'Transfer Before Shipping' }, String)

  assert.deepEqual(facts, [{ label: 'Usually pays by', value: 'Virement avant expédition' }])
})
