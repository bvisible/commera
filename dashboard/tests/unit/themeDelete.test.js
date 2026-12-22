//// Neoffice — added file (no upstream equivalent)
// Deleting a theme made on this site: the row offers it only when the server says so, and the data call keeps the
// list the server answers with, or leaves it alone when the server refuses.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { compileScript, parse } from '@vue/compiler-sfc'
import { createSSRApp, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'

const moduleUrl = (code) => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
const vueUrl = import.meta.resolve('vue')
const useVue = (code) => code.replaceAll('from "vue"', `from '${vueUrl}'`).replaceAll("from 'vue'", `from '${vueUrl}'`)
const stubUrl = moduleUrl(
  `export default { inheritAttrs: false, props: ['label'], template: '<button v-bind="$attrs">{{ label }}<slot /></button>' }`,
)

async function loadThemeRow() {
  const source = await readFile(new URL('../../src/components/storefront/ThemeRow.vue', import.meta.url), 'utf8')
  const compiled = compileScript(parse(source).descriptor, { id: 'theme-row-test', inlineTemplate: true })
  const code = useVue(compiled.content).replace(/import .* from '([^']+)'/g, (line, path) => {
    if (path.endsWith('.vue')) return line.replace(path, stubUrl)
    if (path === 'frappe-ui') {
      return `import Stub from '${stubUrl}'; const Badge = Stub, Button = Stub, useColorScheme = () => ({ resolvedColorScheme: { value: 'light' } })`
    }
    if (path.endsWith('/storefront')) return 'const isStorefrontPublished = true'
    if (path.endsWith('/translation')) return 'const __ = (message) => message'
    return line
  })
  return (await import(moduleUrl(code))).default
}

const render = async (Row, theme) => {
  const app = createSSRApp(Row, { theme })
  app.component('RouterLink', (await import(stubUrl)).default)
  return renderToString(app)
}

test('a theme the server lets go shows a delete button, and no other does', async () => {
  const Row = await loadThemeRow()
  const made = { name: 'Autumn', theme_name: 'Autumn', theme_type: 'Builder', source: 'Made on this site', live: false }

  assert.match(await render(Row, { ...made, can_delete: true }), /data-delete-theme/)
  assert.doesNotMatch(await render(Row, { ...made, can_delete: false }), /data-delete-theme/)
  assert.doesNotMatch(await render(Row, made), /data-delete-theme/)
})

async function loadThemeData(call) {
  const source = await readFile(new URL('../../src/data/theme.js', import.meta.url), 'utf8')
  const code = useVue(source).replace(/import .* from '([^']+)'/g, (line, path) => {
    if (path.endsWith('/adminCaller')) {
      return `const createAdminCaller = () => ({ attempt: async () => ({}), call: (...args) => globalThis.themeDeleteCall(...args), loading: false })`
    }
    return line
  })
  globalThis.themeDeleteCall = call
  return (await import(moduleUrl(code))).useTheme()
}

test('a refused delete leaves the list as it was, and a deleted theme leaves it as the server answers', async () => {
  const refused = await loadThemeData(async () => null)
  refused.themes.value = [{ name: 'Autumn' }, { name: 'Live' }]

  assert.equal(await refused.remove('Live'), false)
  assert.deepEqual(refused.themes.value.map((theme) => theme.name), ['Autumn', 'Live'])

  const calls = []
  const accepted = await loadThemeData(async (method, params) => {
    calls.push([method, params])
    return { themes: [{ name: 'Live' }] }
  })
  accepted.themes.value = [{ name: 'Autumn' }, { name: 'Live' }]

  assert.equal(await accepted.remove('Autumn'), true)
  assert.deepEqual(accepted.themes.value.map((theme) => theme.name), ['Live'])
  assert.deepEqual(calls, [['delete_theme', { theme: 'Autumn' }]])
})

test('the Themes screen asks before deleting, then deletes the theme the person confirmed', async () => {
  const source = await readFile(new URL('../../src/pages/storefront/Themes.vue', import.meta.url), 'utf8')
  // Not inlined: setup() then hands back its bindings, confirmRemove among them.
  const compiled = compileScript(parse(source).descriptor, { id: 'theme-delete-screen-test', inlineTemplate: false })
  const asked = []
  const toasts = []
  const removed = []
  globalThis.themeDeleteScreen = {
    dialog: { confirm: (options) => asked.push(options) },
    toast: { success: (message) => toasts.push(message) },
    theme: {
      themes: ref([]),
      loadError: ref(null),
      loading: ref(false),
      builderInstalled: ref(false),
      load: async () => {},
      activate: async () => {},
      remove: async (name) => (removed.push(name), true),
    },
  }
  const code = useVue(compiled.content).replace(/import .* from '([^']+)'/g, (line, path) => {
    if (path.endsWith('.vue')) return line.replace(path, stubUrl)
    if (path === 'frappe-ui') {
      return `import Stub from '${stubUrl}'; const Button = Stub, Skeleton = Stub, dialog = globalThis.themeDeleteScreen.dialog, toast = globalThis.themeDeleteScreen.toast`
    }
    if (path.endsWith('/theme')) return 'const useTheme = () => globalThis.themeDeleteScreen.theme'
    if (path.endsWith('/storePreview')) return 'const captureMissingThumbnails = () => {}'
    if (path.endsWith('/errors')) return 'const errorMessage = String'
    if (path.endsWith('/translation')) return 'const __ = (message, args = []) => message.replace(/{(\\d)}/g, (_, i) => args[i])'
    if (path.endsWith('/useCreateQuery')) return 'const useCreateQuery = () => {}'
    return line
  })
  const { default: Themes } = await import(moduleUrl(code))
  const { confirmRemove } = Themes.setup({}, { expose() {}, emit() {}, attrs: {}, slots: {} })

  confirmRemove({ name: 'Autumn', theme_name: 'Autumn drop' })

  assert.equal(asked.length, 1)
  assert.equal(asked[0].title, 'Delete Autumn drop?')
  assert.equal(asked[0].theme, 'red')
  assert.deepEqual(removed, [], 'nothing goes before the person confirms')
  await asked[0].onConfirm()
  assert.deepEqual(removed, ['Autumn'])
  assert.deepEqual(toasts, ['Autumn drop deleted'])
})
