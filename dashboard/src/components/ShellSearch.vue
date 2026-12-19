<!-- //// Neoffice — added file (no upstream equivalent): replaces SearchPalette.vue. The search is the shell's bar (nora_shell_bar.js):
//// one field, « In Commera » first, then « In Neoffice », and Nora under the same field. This file only gives it the shop's group. -->
<script setup>
import { onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast, useKeyboardShortcut } from 'frappe-ui'
import { createAdminCaller } from '../data/adminCaller'
import { canUseNora, isAdmin } from '../data/boot'
import { confirmInstallDemoData } from '../data/demoData'
import { openImport } from '../data/importFlow'
import { NORA_STARTERS, openNora } from '../data/nora'
import { usePluginRun } from '../data/recordPlugins'
import { commeraProvider } from '../data/shellProvider'
import { configureShellBar, loadShellBar, shellBar, whenShellBar } from '../data/shellBar'
import { __ } from '../data/translation'
import { openAppearancePicker } from '../ia/appearancePicker'
import { CREATE_COMMANDS, navigationCommands } from '../ia/commands'
import { activeNavTarget, productName, sections } from '../ia/nav'
import { pluginCommands, pluginPageCommands } from '../ia/plugins'
import { search } from '../ia/search'
import { SETTINGS_TABS, openSettings } from '../ia/settings'

const router = useRouter()
const route = useRoute()
const push = (target) => router.push(target)

const withRun = (command) => ({ ...command, run: command.run ?? (() => push(command.to)) })

const GO_TO = [...navigationCommands(sections), ...pluginPageCommands()].map(withRun)

const CREATE = [
  ...(isAdmin ? CREATE_COMMANDS.map(withRun) : []),
  { id: 'import', label: __('Import products from CSV'), icon: 'lucide-upload', keywords: ['csv', 'bulk', 'shopify', 'migrate'], run: openImport },
  { id: 'receive', label: __('Add stock'), icon: 'lucide-package-plus', keywords: ['inward', 'grn', 'receive'], run: () => push('/inventory') },
  { id: 'demo-data', label: __('Install demo data'), icon: 'lucide-database', keywords: ['demo', 'sample', 'seed', 'example'], run: confirmInstallDemoData },
]

const SETTINGS = [
  { id: 'settings', label: __('Open settings'), icon: 'lucide-settings', keywords: ['preferences', 'config'], run: () => openSettings() },
  { id: 'appearance', label: __('Appearance'), icon: 'lucide-sun-moon', keywords: ['theme', 'dark', 'light', 'colour', 'color', 'mode', 'settings'], run: openAppearancePicker },
  ...SETTINGS_TABS.map((tab) => ({
    id: `settings-${tab.value}`,
    label: tab.label,
    icon: tab.icon,
    keywords: ['settings', ...tab.keywords],
    run: () => openSettings(tab.value),
  })),
]

const runPluginCommand = usePluginRun('plugins.run_command', (entry) => ({ key: entry.key }))

const PLUGINS = pluginCommands().map((command) => ({ ...command, suffix: command.appTitle, run: () => runPluginCommand(command.entry) }))

// What is typed picks the commands: the bar's own filter only sorts the rows the reads answered.
function matchingCommands(text) {
  const needle = text.trim().toLowerCase()
  return [...GO_TO, ...CREATE, ...SETTINGS, ...PLUGINS].filter((command) =>
    [command.label, command.suffix ?? '', ...command.keywords].some((word) => word.toLowerCase().includes(needle)),
  )
}

// A refusal is told to nobody: a person without the right to read orders still finds the products.
const callers = { catalog: createAdminCaller('catalog.'), orders: createAdminCaller('orders.'), customers: createAdminCaller('customers.') }
const read = (caller, method) => async (params) => (await caller.attempt(method, params, { quiet: true })).data

const provider = commeraProvider({
  push,
  reads: {
    products: read(callers.catalog, 'get_products'),
    orders: read(callers.orders, 'get_orders'),
    customers: read(callers.customers, 'get_customers'),
    collections: read(callers.catalog, 'list_collections'),
  },
  commands: matchingCommands,
  places: () => GO_TO,
  starters: canUseNora ? NORA_STARTERS : [],
  where: () => {
    const page = GO_TO.find((command) => command.to === activeNavTarget(route.path))
    return page ? `${productName} · ${page.label}` : productName
  },
})

const registered = new WeakSet()

function offerGroup(bar) {
  if (registered.has(bar)) return
  registered.add(bar)
  bar.register(provider)
  configureShellBar(bar)
}

async function openBar() {
  const bar = await loadShellBar()
  if (!bar) {
    toast.error(__('Search could not open. Reload the page and try again.'))
    return
  }
  offerGroup(bar)
  bar.open({ mode: 'search' })
}

function toggleBar() {
  const bar = shellBar()
  if (bar?.isOpen()) bar.close()
  else openBar()
}

useKeyboardShortcut({ combo: 'Mod+K', description: __('Search'), handler: toggleBar, allowInInput: true })

//// Neoffice — Nora's key, which Flow's own panel binds on Frappe 16: here the dashboard opens her in the bar.
if (canUseNora) useKeyboardShortcut({ combo: 'Mod+I', description: __('Ask Nora'), handler: () => openNora() })

// The sidebar row, the chrome's search field and the phone's menu all say « search » by setting this flag.
watch(
  () => search.open,
  (open) => {
    if (!open) return
    search.open = false
    openBar()
  },
)

onMounted(() => {
  whenShellBar(offerGroup)
  // Ready before the first Ctrl+K: fetched once the page has settled, never in its way.
  const preload = () => loadShellBar()
  if (globalThis.requestIdleCallback) globalThis.requestIdleCallback(preload, { timeout: 4000 })
  else setTimeout(preload, 2000)
})
</script>

<template>
  <span hidden aria-hidden="true" />
</template>
