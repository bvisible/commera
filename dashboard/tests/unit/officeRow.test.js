// //// Neoffice — added file (no upstream equivalent): the way back to Neoffice heads the phone's "More" sheet.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

const moduleUrl = (source) => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`

// `boot.js` is read once at import, so each account gets a copy of the module on a boot of its own.
async function rowOf({ hasDesk, theme }) {
  const sent = JSON.stringify({ has_desk: hasDesk, neoffice_theme: theme })
  const boot = moduleUrl(`export const bootValue = (key, fallback) => (${sent})[key] ?? fallback`)
  const source = await readFile(new URL('../../src/ia/officeRow.js', import.meta.url), 'utf8')
  return (await import(moduleUrl(source.replace("'../data/boot'", `'${boot}'`)))).officeRow
}

test("an account of the desk has the way back to Neoffice, which is another application's page", async () => {
  const row = await rowOf({ hasDesk: true, theme: true })
  assert.equal(row.label, 'Neoffice')
  assert.equal(row.href, '/app')
  assert.match(row.icon, /^\/assets\/neoffice_theme\//)
})

test('nobody the desk sends back here, and nobody on a site without the theme, is offered it', async () => {
  assert.equal(await rowOf({ hasDesk: false, theme: true }), null)
  assert.equal(await rowOf({ hasDesk: true, theme: false }), null)
  assert.equal(await rowOf({ theme: true }), null)
})

test('the sheet draws it as a link, before anything else', async () => {
  const sheet = (await readFile(new URL('../../src/components/MobileLayout.vue', import.meta.url), 'utf8')).split('<BottomSheet')[1]
  assert.match(sheet, /<a :href="officeRow\.href"/)
  assert.ok(sheet.indexOf('officeRow') < sheet.indexOf('<TrialCard'))
})
