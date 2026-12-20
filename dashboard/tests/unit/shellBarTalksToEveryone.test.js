// //// Neoffice — added file (no upstream equivalent): the shell's bar of the shop talks to every person it is offered to.
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { test } from 'node:test'

const SRC = new URL('../../src/', import.meta.url)

function sources(dir = SRC) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const at = new URL(entry.name + (entry.isDirectory() ? '/' : ''), dir)
    if (entry.isDirectory()) return sources(at)
    return /\.(js|vue)$/.test(entry.name) ? [{ name: at.pathname.split('/src/')[1], text: readFileSync(at, 'utf8') }] : []
  })
}

// the code, not its comments (which tell why)
const code = (text) => text.replace(/<!--[\s\S]*?-->/g, '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '')

// A person without store-admin rights who reaches the shop (a lone `Commera User`) sees the Nora button of the shell: a press on it
// must open her, and she refuses what the person may not read. `can_use_nora` stays the admin's entry (sidebar row, starters, Mod+I),
// but it never decides whether the door talks: the door's `configure({ talk: false })` made the button a dead one with a toast.
test('nothing of the shop switches the door\'s conversation off', () => {
  for (const { name, text } of sources()) {
    assert.doesNotMatch(code(text), /\.configure\(\s*\{[^}]*talk/, `${name} turns the door's talk off for some people`)
    assert.doesNotMatch(code(text), /configureShellBar/, `${name} still configures the door`)
  }
})

test('the admin\'s entry stays the admin\'s: the starters and the key are still behind can_use_nora', () => {
  const search = code(sources().find(({ name }) => name === 'components/ShellSearch.vue').text)
  assert.match(search, /starters:\s*canUseNora\s*\?\s*NORA_STARTERS\s*:\s*\[\]/)
  assert.match(search, /if \(canUseNora\) useKeyboardShortcut\(\{ combo: 'Mod\+I'/)
})
