//// Neoffice — added file (no upstream equivalent): the row of the questions about the products, under the reviews.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

const read = async (boot) => {
  Object.assign(globalThis, boot)
  // A query makes node read the module again: the boot is read once, when it loads.
  const { CORE_SECTIONS } = await import(`../../src/ia/navItems.js?boot=${JSON.stringify(boot)}`)
  for (const key of Object.keys(boot)) delete globalThis[key]
  return CORE_SECTIONS.find((section) => section.id === 'storefront').items.map((item) => item.to)
}

test('who runs the shop finds the questions under the reviews, where the theme keeps them', async () => {
  assert.deepEqual((await read({ neoffice_theme: true, is_admin: true })).slice(-2), ['/reviews', '/questions'])
  assert.ok(!(await read({ neoffice_theme: true, is_admin: false })).includes('/questions'))
  assert.ok(!(await read({ neoffice_theme: false, is_admin: true })).includes('/questions'))
})

test('the row has a drawing in both menus', async () => {
  const { cockpitIcon } = await import('../../src/ia/cockpitNav.js')
  assert.equal(cockpitIcon({ to: '/questions' }), 'lucide-message-circle')
  const symbols = readFileSync(new URL('../../../commera/public/icons/module-icons.svg', import.meta.url), 'utf8')
  assert.match(symbols, /id="icon-commera-questions-soft"/)
})
