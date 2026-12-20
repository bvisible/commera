// //// Neoffice — added file (no upstream equivalent): how the dashboard opens Nora in the shell's search bar and sends her starters.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, test } from 'node:test'
import { NORA_STARTERS, declareSelection, openNora, setDoorLoader } from '../../src/data/nora.js'

afterEach(() => {
  declareSelection('Sales Order', []) // a test never leaves its ticked rows to the next
  setDoorLoader(null)
  delete globalThis.frappe
  delete globalThis.document
  delete globalThis.nora
})

const door = (opened) => ({ openTalk: (prompt) => opened.push(prompt) })

test('with the door on the page, the entry opens Nora in the bar and a starter is sent in it', async () => {
  const opened = []
  // The door's own entry opens the bar on Nora (`openTalk`), with the sentence when there is one.
  globalThis.nora = { shell_bar: door(opened) }
  await openNora('Where are my parcels at?')
  openNora()
  assert.deepEqual(opened, ['Where are my parcels at?', undefined])
})

test('a press that comes before the door asks for it, once, and the sentence goes when it is there', async () => {
  const opened = []
  let asked = 0
  setDoorLoader(async () => {
    asked += 1
    return door(opened)
  })
  await openNora('Create a discount for me')
  assert.equal(asked, 1)
  assert.deepEqual(opened, ['Create a discount for me'])
})

test('the entry loads nothing of nora\'s conversation itself: the door is the one loader', () => {
  // the code, not its comments (which tell the story of the chrome orb it used to click)
  const source = readFileSync(new URL('../../src/data/nora.js', import.meta.url), 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
  assert.doesNotMatch(source, /nc-nora|click\(\)|loadChatByPill|quick_chat_assets|querySelector/, 'no click on the chrome\'s orb to get her loaded')
  assert.doesNotMatch(source, /createElement|appendChild|\.src\s*=/, 'no script of nora\'s is added by this file')
})

test('without the door and without a way to ask for it, or when it does not load, the console says so and nothing is sent', async () => {
  const warnings = []
  const warn = console.warn
  console.warn = (message) => warnings.push(message)
  try {
    assert.equal(await openNora('Hello'), undefined)
    setDoorLoader(async () => null)
    assert.equal(await openNora('Hello'), undefined)
  } finally {
    console.warn = warn
  }
  assert.equal(warnings.length, 2)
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

test('the rows ticked on a list reach a live chat as facts, and emptying them takes them back', () => {
  const calls = []
  globalThis.frappe = chatWithSelection(calls)
  declareSelection('Sales Order', ['SO-1', 'SO-2'])
  declareSelection('Sales Order', [])
  assert.deepEqual(calls, [
    ['selection', 'Sales Order', ['SO-1', 'SO-2']],
    ['selection', 'Sales Order', []],
  ])
})

test('a chat without the selection door is left alone', () => {
  const calls = []
  globalThis.frappe = { ui: { NoraQuickChat: { show: () => calls.push(['show']) } } } // an older Nora without setSelection
  declareSelection('Sales Order', ['SO-9'])
  assert.deepEqual(calls, [])
})

test('the ticked rows are left on the page for a chat that does not exist yet, and taken back with the list', () => {
  globalThis.frappe = { ui: {} } // no chat loaded: the door loads it only when the merchant asks
  declareSelection('Sales Order', ['SO-1', 'SO-2'])
  assert.deepEqual(globalThis.neoPageSelection, { doctype: 'Sales Order', names: ['SO-1', 'SO-2'] })
  declareSelection('Sales Order', [])
  assert.equal(globalThis.neoPageSelection, null)
})
