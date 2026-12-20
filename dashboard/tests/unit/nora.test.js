// //// Neoffice — added file (no upstream equivalent): how the dashboard opens Nora in the shell's search bar and sends her starters.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, test } from 'node:test'
import { NORA_STARTERS, declareSelection, loadChatByPill, openNora } from '../../src/data/nora.js'

afterEach(() => {
  declareSelection('Sales Order', []) // a test never leaves its ticked rows to the next
  delete globalThis.frappe
  delete globalThis.document
  delete globalThis.nora
})

const loadedChat = (calls) => ({
  ui: { NoraQuickChat: { show: () => calls.push(['show']), ask: (prompt) => calls.push(['ask', prompt]) } },
})

test('with the chat loaded, the entry opens it and a starter is asked in it', () => {
  const calls = []
  globalThis.frappe = loadedChat(calls)
  openNora()
  openNora('Where are my parcels at?')
  assert.deepEqual(calls, [['show'], ['ask', 'Where are my parcels at?']])
})

test('with the chat not loaded, the chrome orb loads it and the sentence goes once it is there', async () => {
  const calls = []
  let clicks = 0
  const orb = {
    click: () => {
      clicks += 1
      setTimeout(() => (globalThis.frappe = loadedChat(calls)), 150)
    },
  }
  globalThis.document = { querySelector: (selector) => (selector === '.nc-nora' ? orb : null) }
  await openNora('Create a discount for me')
  assert.equal(clicks, 1)
  assert.deepEqual(calls, [['ask', 'Create a discount for me']])
})

test('without the chat and without the chrome orb it says so in the console and sends nothing', () => {
  globalThis.document = { querySelector: () => null }
  const warnings = []
  const warn = console.warn
  console.warn = (message) => warnings.push(message)
  try {
    assert.equal(openNora('Hello'), undefined)
  } finally {
    console.warn = warn
  }
  assert.equal(warnings.length, 1)
})

test('the three starters carry a label and an ordinary sentence, never a command', () => {
  assert.equal(NORA_STARTERS.length, 3)
  for (const starter of NORA_STARTERS) {
    assert.ok(starter.label && starter.prompt, starter.id)
    assert.ok(!/^[/!]/.test(starter.prompt), `${starter.id} is a sentence Nora reads, not a command`)
  }
})

test('the orb component binds its image paths: a literal /assets path in a template fails the frontend build', () => {
  const source = readFileSync(new URL('../../src/components/NoraIcon.vue', import.meta.url), 'utf8')
  assert.ok(!/\s(src|srcset)="\//.test(source), 'a literal path would be resolved by the bundler as a module')
  assert.match(source, /:srcset="/)
  assert.match(source, /:src="/)
})

const chatWithSelection = (calls) => ({
  ui: {
    NoraQuickChat: {
      show: () => calls.push(['show']),
      ask: (prompt) => calls.push(['ask', prompt]),
      setSelection: (doctype, names) => calls.push(['selection', doctype, names]),
    },
  },
})

test('the rows ticked on a list reach the chat as facts, and emptying them takes them back', () => {
  const calls = []
  globalThis.frappe = chatWithSelection(calls)
  declareSelection('Sales Order', ['SO-1', 'SO-2'])
  declareSelection('Sales Order', [])
  assert.deepEqual(calls, [
    ['selection', 'Sales Order', ['SO-1', 'SO-2']],
    ['selection', 'Sales Order', []],
  ])
})

test('rows ticked before the chat was loaded are told to it when the entry opens it', () => {
  const calls = []
  declareSelection('Sales Order', ['SO-1', 'SO-3'])
  globalThis.frappe = chatWithSelection(calls)
  openNora('Prepare the shipping of these orders')
  assert.deepEqual(calls, [
    ['selection', 'Sales Order', ['SO-1', 'SO-3']],
    ['ask', 'Prepare the shipping of these orders'],
  ])
})

test('rows taken back are not told again, and a chat without the selection door is left alone', () => {
  const calls = []
  declareSelection('Sales Order', ['SO-1'])
  declareSelection('Sales Order', [])
  globalThis.frappe = chatWithSelection(calls)
  openNora()
  assert.deepEqual(calls, [['show']])
  globalThis.frappe = loadedChat(calls) // an older Nora without setSelection
  declareSelection('Sales Order', ['SO-9'])
  openNora()
  assert.deepEqual(calls, [['show'], ['show']])
})

test('the ticked rows are left on the page for a chat that does not exist yet, and taken back with the list', () => {
  globalThis.frappe = { ui: {} } // no chat loaded: the orb loads it only when the merchant asks
  declareSelection('Sales Order', ['SO-1', 'SO-2'])
  assert.deepEqual(globalThis.neoPageSelection, { doctype: 'Sales Order', names: ['SO-1', 'SO-2'] })
  declareSelection('Sales Order', [])
  assert.equal(globalThis.neoPageSelection, null)
})

test('with the shell bar on the page and the chat not loaded, the entry opens the bar on Nora with the sentence', async () => {
  const opened = []
  // The door's own entry opens the bar on Nora (`openTalk`), with the sentence when there is one.
  globalThis.nora = { shell_bar: { openTalk: (prompt) => opened.push(prompt) } }
  await openNora('Where are my parcels at?')
  openNora()
  assert.deepEqual(opened, ['Where are my parcels at?', undefined])
})

test('the bar asks the page for the conversation: the chrome orb loads it, and a chat already there is handed back at once', async () => {
  let clicks = 0
  const orb = {
    click: () => {
      clicks += 1
      setTimeout(() => (globalThis.frappe = { ui: { NoraQuickChat: { show: () => {} } } }), 120)
    },
  }
  globalThis.document = { querySelector: (selector) => (selector === '.nc-nora' ? orb : null) }
  const chat = await loadChatByPill()
  assert.equal(clicks, 1)
  assert.equal(typeof chat.show, 'function')
  assert.equal(await loadChatByPill(), chat, 'a chat already loaded needs no second click')
  assert.equal(clicks, 1)
})

test('with neither the chat nor the orb, the bar is told nothing came, and the console says why', async () => {
  globalThis.document = { querySelector: () => null }
  const warn = console.warn
  console.warn = () => {}
  try {
    assert.equal(await loadChatByPill(), undefined)
  } finally {
    console.warn = warn
  }
})
