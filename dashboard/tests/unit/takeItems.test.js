//// Neoffice — added file (no upstream equivalent).
// « Take an item from Neoffice » shares the import's state: what is left from one window must not be shown by the other.
import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test, { beforeEach } from 'node:test'

const stub = (source) => ({ url: `data:text/javascript,${encodeURIComponent(source)}`, shortCircuit: true })
const API = `import { reactive } from '${import.meta.resolve('vue')}'
const request = (path, options) => reactive({ loading: false, error: null, data: null,
  async fetch() { this.loading = true; const data = await globalThis.server(path, options.params?.()); this.loading = false; return (this.data = data) },
  async submit(params) { return (this.data = await globalThis.server(path, params)) } })
export const useAdminRead = (path, options = {}) => request(path, options)
export const useAdminAction = (path, options = {}) => request(path, options)
export const trySubmit = async (action, params) => { try { await action.submit(params); return true } catch (error) { action.error = error; return false } }`
registerHooks({
  resolve(specifier, context, next) {
    if (specifier === './api') return stub(API)
    if (specifier === 'frappe-ui') return stub('export const toast = { error() {} }')
    if (specifier.startsWith('.') && !specifier.endsWith('.js')) return next(`${specifier}.js`, context)
    return next(specifier, context)
  },
})
const { imp, closeImport, openImport, resetImport } = await import('../../src/data/importFlow.js')
const { loadErpnextSelection } = await import('../../src/data/erpnextImport.js')
const { addProduct, closeAddProduct, openAddProduct } = await import('../../src/data/addProduct.js')
const take = await import('../../src/data/takeItems.js')

const ITEMS = ['I1', 'I2', 'I3'].map((item_code) => ({ item_code, preselected: true }))
const settle = () => new Promise((resolve) => setTimeout(resolve))

beforeEach(() => {
  globalThis.server = async () => ({ items: ITEMS, total: 3, skipped: [], webshop_total: 0 })
  closeImport()
  take.closeTakeItems()
  resetImport()
  take.adding.view = 'choice'
})

test('« Add product » asks where it comes from, and the form opens only for a new product', () => {
  take.adding.view = ''
  openAddProduct()
  assert.deepEqual([take.adding.view, addProduct.open], ['choice', false])
  take.openNewProduct()
  assert.deepEqual([take.adding.view, addProduct.open], ['', true])
  closeAddProduct()
  openAddProduct()
  assert.deepEqual([take.adding.view, addProduct.open], ['choice', false])
})

test('what is ticked while the list is still loading stays ticked, and nothing else is', async () => {
  take.openTakeItems()
  const loading = loadErpnextSelection()
  imp.erpnext.selected = ['I2']
  await loading
  assert.equal(imp.erpnext.selectionReady, true)
  assert.deepEqual(imp.erpnext.selected, ['I2'])
})

test('nothing is ticked in advance', async () => {
  take.openTakeItems()
  await loadErpnextSelection()
  assert.deepEqual([imp.erpnext.selected, imp.erpnext.selectionReady], [[], true])
})

test('the import itself still ticks what the server proposes', async () => {
  take.adding.view = ''
  await loadErpnextSelection()
  assert.deepEqual(imp.erpnext.selected, ['I1', 'I2', 'I3'])
})

test('an import seen to its end in its own window does not come back in « Add product »', async () => {
  for (const phase of ['done', 'failed']) {
    openImport('erpnext')
    imp.phase = phase
    closeImport()
    take.adding.view = 'choice'
    await take.beginChoice()
    assert.equal(take.adding.view, 'choice', phase)
    resetImport()
  }
})

test('a run that is on, or that ended while the window was closed, is shown first, once', async () => {
  take.openTakeItems()
  imp.phase = 'running'
  await take.beginChoice()
  assert.equal(take.adding.view, 'run')

  imp.phase = 'done'
  take.noteUnseenEnd()
  take.adding.view = 'choice'
  await take.beginChoice()
  assert.equal(take.adding.view, 'run')

  take.closeTakeItems()
  take.adding.view = 'choice'
  await take.beginChoice()
  assert.equal(take.adding.view, 'choice')
})

test('after a refusal, back to the items keeps the ticks and leaves the refusal behind', async () => {
  take.openTakeItems()
  Object.assign(imp.erpnext, { selected: ['I2'], startFailed: true })
  imp.phase = 'failed'
  take.backToList()
  assert.deepEqual([take.adding.view, imp.phase, imp.erpnext.selected], ['pick', 'idle', ['I2']])
  take.adding.view = 'choice'
  await take.beginChoice()
  assert.equal(take.adding.view, 'choice')
})

test('after a run that stopped halfway, the list is read again', () => {
  take.openTakeItems()
  Object.assign(imp.erpnext, { selected: ['I1', 'I2'], selectionReady: true, status: { created: 1 } })
  imp.phase = 'failed'
  take.backToList()
  assert.deepEqual([take.adding.view, imp.phase, imp.erpnext.selected, imp.erpnext.selectionReady], ['pick', 'idle', [], false])
})

test('a sheet asked for and left leaves the import with its two sources', () => {
  take.openSheetImport()
  assert.equal(imp.open, true)
  closeImport()
  openImport()
  assert.equal(imp.hasSourceChoice, true)
})

test('the count of what is left is said only once the server answered', async () => {
  let answer
  globalThis.server = () => new Promise((resolve) => (answer = resolve))
  const asked = take.beginChoice()
  await settle()
  assert.equal(take.itemsLeft.value, null)
  answer({ items: [], total: 214, skipped: [{}, {}] })
  await asked
  assert.deepEqual(take.itemsLeft.value, { total: 214, skipped: 2 })
})
