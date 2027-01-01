//// Neoffice — added file (no upstream equivalent): a theme made on this site is deleted from its card when the server allows it,
//// after a question, and the list is then the one the server answers with.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { compileScript, parse } from '@vue/compiler-sfc'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'

const moduleUrl = (code) => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
const vueUrl = import.meta.resolve('vue')
const useVue = (code) => code.replaceAll('from "vue"', `from '${vueUrl}'`).replaceAll("from 'vue'", `from '${vueUrl}'`)
// Says the actions it is given, as the menu of a card does.
const stubUrl = moduleUrl(
  `export default { inheritAttrs: false, props: ['label', 'options'], template: '<div>{{ label }}<i v-for="option in options">{{ option.label }}</i><slot name="actions" /><slot /></div>' }`,
)

async function loadThemeCard() {
  const source = await readFile(new URL('../../src/components/storefront/LibraryThemeCard.vue', import.meta.url), 'utf8')
  const compiled = compileScript(parse(source).descriptor, { id: 'theme-card-test', inlineTemplate: true })
  const code = useVue(compiled.content).replace(/import .* from '([^']+)'/g, (line, path) => {
    if (path.endsWith('.vue')) return line.replace(path, stubUrl)
    if (path === 'frappe-ui') return `import Stub from '${stubUrl}'; const Button = Stub, Dropdown = Stub`
    if (path.endsWith('/useThemeSummary')) {
      return `import { ref as held } from '${vueUrl}'; const useThemeSummary = () => ({ isClassic: held(false), summary: held(''), editorRoute: held(null), builderUrl: held(null), thumbnail: held(null) })`
    }
    if (path.endsWith('/translation')) return 'const __ = (message) => message'
    return line
  })
  return (await import(moduleUrl(code))).default
}

const render = (Card, theme) => renderToString(createSSRApp(Card, { theme }))

test('a theme the server lets go offers Delete, and no other does', async () => {
  const Card = await loadThemeCard()
  const made = { name: 'Autumn', theme_name: 'Autumn', theme_type: 'Builder', source: 'Made on this site', live: false }

  assert.match(await render(Card, { ...made, can_delete: true }), /Delete/)
  assert.doesNotMatch(await render(Card, { ...made, can_delete: false }), /Delete/)
  assert.doesNotMatch(await render(Card, made), /Delete/)
})

async function loadThemeData(call) {
  const source = await readFile(new URL('../../src/data/theme.js', import.meta.url), 'utf8')
  const code = useVue(source).replace(/import .* from '([^']+)'/g, (line, path) => {
    if (path.endsWith('/adminCaller')) {
      return `const createAdminCaller = () => ({ attempt: async () => ({}), call: (...args) => globalThis.themeDelete.call(...args), loading: false })`
    }
    if (path === 'frappe-ui') return 'const { dialog, toast } = globalThis.themeDelete'
    if (path.endsWith('/storefront')) return 'const isStorefrontPublished = { value: true }'
    if (path.endsWith('/translation')) return 'const __ = (message, args = []) => message.replace(/{(\\d)}/g, (_, i) => args[i])'
    return line
  })
  const asked = []
  const toasts = []
  globalThis.themeDelete = {
    call,
    dialog: { danger: (options) => asked.push(options) },
    toast: { success: (message) => toasts.push(message), dismiss() {} },
  }
  // A module each time: the list it holds is shared by the screens.
  const { useTheme } = await import(moduleUrl(`${code}\n// ${Math.random()}`))
  return { ...useTheme(), asked, toasts }
}

test('the Themes screen asks before deleting, then deletes the theme the person confirmed', async () => {
  const calls = []
  const screen = await loadThemeData(async (method, params) => {
    calls.push([method, params])
    return { themes: [{ name: 'Live' }] }
  })
  screen.themes.value = [{ name: 'Autumn' }, { name: 'Live' }]

  screen.confirmDelete({ name: 'Autumn', theme_name: 'Autumn drop', theme_type: 'Builder' })

  assert.equal(screen.asked.length, 1)
  assert.equal(screen.asked[0].title, 'Delete Autumn drop?')
  assert.match(screen.asked[0].message, /pages in Frappe Builder are deleted for good/)
  assert.deepEqual(calls, [], 'nothing goes before the person confirms')
  await screen.asked[0].onConfirm()
  assert.deepEqual(calls, [['delete_theme', { theme: 'Autumn' }]])
  assert.deepEqual(screen.themes.value.map((theme) => theme.name), ['Live'])
  assert.deepEqual(screen.toasts, ['Autumn drop deleted'])
})

test('a refused delete leaves the list as it was', async () => {
  const screen = await loadThemeData(async () => null)
  screen.themes.value = [{ name: 'Autumn' }, { name: 'Live' }]

  screen.confirmDelete({ name: 'Live', theme_name: 'Live', theme_type: 'Sections' })
  await screen.asked[0].onConfirm()

  assert.deepEqual(screen.themes.value.map((theme) => theme.name), ['Autumn', 'Live'])
  assert.deepEqual(screen.toasts, [])
})
