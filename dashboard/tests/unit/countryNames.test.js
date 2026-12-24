//// Neoffice — added file (no upstream equivalent): a country is kept by its English name and read in the merchant's language.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { compileScript, parse } from '@vue/compiler-sfc'
import { createSSRApp, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'

const FRENCH = { Switzerland: 'Suisse', Germany: 'Allemagne', 'Remove {0}': 'Retirer {0}' }
globalThis.countryTest = {
  __: (text, values = []) => (FRENCH[text] ?? text)?.replace(/\{(\d)\}/g, (_, index) => values[index]),
  offered: [],
}
const moduleUrl = (code) => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
const vueUrl = import.meta.resolve('vue')
const stub = moduleUrl(`export default {
  inheritAttrs: false,
  props: ['options', 'ariaLabel'],
  template: '<b :title="ariaLabel"><slot />{{ (options || []).map((o) => o.label + "=" + o.value).join(",") }}</b>',
}`)

async function render(path, props) {
  const source = await readFile(new URL(`../../src/components/settings/${path}`, import.meta.url), 'utf8')
  const { content } = compileScript(parse(source).descriptor, { id: 'countries', inlineTemplate: true })
  const code = content.replaceAll('from "vue"', `from '${vueUrl}'`).replace(/import \{(.*)\} from '([^']+)'.*/g, (line, names, from) => {
    if (from === 'vue') return line.replace("'vue'", `'${vueUrl}'`)
    if (from === 'frappe-ui') return `import Stub from '${stub}'; const ${names.split(',').map((name) => `${name.trim()} = Stub`).join(', ')}`
    if (from.endsWith('/translation')) return 'const { __ } = globalThis.countryTest'
    if (from.endsWith('/linkSearch')) return 'const useLinkSearch = (...args) => globalThis.countryTest.search(...args)'
    if (from.endsWith('/markets')) return 'const { marketStore } = globalThis.countryTest'
    return line
  })
  const { default: component } = await import(moduleUrl(code))
  const app = createSSRApp(component, props)
  app.config.globalProperties.__ = globalThis.countryTest.__
  return renderToString(app)
}

test("a market's countries are read, and offered in order, in the merchant's language", async () => {
  globalThis.countryTest.marketStore = {
    choices: ref({ countries: [{ name: 'France' }, { name: 'Germany' }, { name: 'Switzerland' }] }),
    ownersExcept: () => new Map(),
  }
  const page = await render('markets/MarketCountries.vue', { countries: ['Switzerland'] })
  assert.match(page, /Retirer Suisse/)
  assert.doesNotMatch(page, /Switzerland/)
  assert.match(page, /Allemagne=Germany,France=France/)
})

test('a chosen country shows its name before any search, and that name is no search', async () => {
  let committed
  globalThis.countryTest.search = (path, params, value) => {
    committed = value()
    return { open: ref(false), query: ref(''), results: { data: [], loading: false } }
  }
  const page = await render('SettingsLinkControl.vue', { field: { options: 'Country' }, modelValue: 'Switzerland', optionsPath: 'x' })
  assert.match(page, /Suisse=Switzerland/)
  assert.equal(committed, 'Suisse')
  await render('SettingsLinkControl.vue', { field: { options: 'Price List' }, modelValue: 'Germany', optionsPath: 'x' })
  assert.equal(committed, 'Germany', 'any other record keeps its own name')
})
