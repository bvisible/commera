// //// Neoffice — added file (no upstream equivalent): the way back to Neoffice heads the phone's "More" sheet.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

const moduleUrl = (source) => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`

// `boot.js` is read once at import, so each account gets a copy of the module on a boot of its own.
async function rowOf({ isAdmin, theme }) {
  const boot = moduleUrl(`export const isAdmin = ${isAdmin}; export const bootValue = () => ${theme} // ${isAdmin}${theme}`)
  const source = await readFile(new URL('../../src/ia/officeRow.js', import.meta.url), 'utf8')
  return (await import(moduleUrl(source.replace("'../data/boot'", `'${boot}'`)))).officeRow
}

test("the store's admin has the way back to Neoffice, which is another application's page", async () => {
  const row = await rowOf({ isAdmin: true, theme: true })
  assert.equal(row.label, 'Neoffice')
  assert.equal(row.href, '/app')
  assert.match(row.icon, /^\/assets\/neoffice_theme\//)
})

test('nobody the desk sends back here, and nobody on a site without the theme, is offered it', async () => {
  assert.equal(await rowOf({ isAdmin: false, theme: true }), null)
  assert.equal(await rowOf({ isAdmin: true, theme: false }), null)
})

test('the sheet draws it as a link, before anything else', async () => {
  const sheet = (await readFile(new URL('../../src/components/MobileLayout.vue', import.meta.url), 'utf8')).split('<BottomSheet')[1]
  assert.match(sheet, /<a :href="officeRow\.href"/)
  assert.ok(sheet.indexOf('officeRow') < sheet.indexOf('<TrialCard'))
})
