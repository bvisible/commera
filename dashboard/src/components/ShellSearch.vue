<!-- //// Neoffice — added file (no upstream equivalent): replaces SearchPalette.vue. The search is the desk's own answering bar, brought
//// here by nora's door (nora_shell_bar.js): one field, « In Commera » first, then « In Neoffice », and Nora in the same bar.
//// This file only gives it the shop's group. -->
<script setup>
import { onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { toast, useKeyboardShortcut } from 'frappe-ui'
import { createAdminCaller } from '../data/adminCaller'
import { canUseNora, isAdmin } from '../data/boot'
import { confirmInstallDemoData } from '../data/demoData'
import { openImport } from '../data/importFlow'
import { NORA_STARTERS, openNora, setDoorLoader } from '../data/nora'
import { usePluginRun } from '../data/recordPlugins'
import { commeraProvider } from '../data/shellProvider'
import { loadShellBar, shellBar, whenShellBar } from '../data/shellBar'
import { __ } from '../data/translation'
import { openAppearancePicker } from '../ia/appearancePicker'
import { CREATE_COMMANDS, navigationCommands } from '../ia/commands'
import { sections } from '../ia/nav'
import { pluginCommands, pluginPageCommands } from '../ia/plugins'
import { search } from '../ia/search'
import { offeredCommands, shopReads } from '../ia/searchScope'
import { SETTINGS_TABS, openSettings } from '../ia/settings'

const router = useRouter()
const push = (target) => router.push(target)

const withRun = (command) => ({ ...command, run: command.run ?? (() => push(command.to)) })

const GO_TO = [...navigationCommands(sections), ...pluginPageCommands()].map(withRun)

const CREATE = [
  ...(isAdmin ? CREATE_COMMANDS.map(withRun) : []),
  { id: 'import', label: __('Import products from CSV'), icon: 'lucide-upload', keywords: ['csv', 'bulk', 'shopify', 'migrate'], run: openImport },
  { id: 'receive', label: __('Add stock'), icon: 'lucide-package-plus', keywords: ['inward', 'grn', 'receive'], run: () => push('/inventory') },
  { id: 'demo-data', label: __('Install demo data'), icon: 'lucide-database', keywords: ['demo', 'sample', 'seed', 'example'], run: confirmInstallDemoData },
]

// The appearance picker is mounted for everyone; the settings dialog is the store admin's.
const APPEARANCE = [
  { id: 'appearance', label: __('Appearance'), icon: 'lucide-sun-moon', keywords: ['theme', 'dark', 'light', 'colour', 'color', 'mode', 'settings'], run: openAppearancePicker },
]

const SETTINGS = [
  { id: 'settings', label: __('Open settings'), icon: 'lucide-settings', keywords: ['preferences', 'config'], run: () => openSettings() },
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
  return offeredCommands({ isAdmin, goTo: GO_TO, create: CREATE, appearance: APPEARANCE, settings: SETTINGS, plugins: PLUGINS }).filter((command) =>
    [command.label, command.suffix ?? '', ...command.keywords].some((word) => word.toLowerCase().includes(needle)),
  )
}

// A refusal is told to nobody: a person without the right to read orders still finds the products.
const callers = { catalog: createAdminCaller('catalog.'), orders: createAdminCaller('orders.'), customers: createAdminCaller('customers.') }
const read = (caller, method) => async (params) => (await caller.attempt(method, params, { quiet: true })).data

const provider = commeraProvider({
  push,
  reads: shopReads(isAdmin, {
    products: read(callers.catalog, 'get_products'),
    orders: read(callers.orders, 'get_orders'),
    customers: read(callers.customers, 'get_customers'),
    collections: read(callers.catalog, 'list_collections'),
  }),
  commands: matchingCommands,
  starters: canUseNora ? NORA_STARTERS : [],
})

//// Neoffice — a press on Nora's button that comes before the door is on the page asks for it through this loader (data/nora.js)
setDoorLoader(loadShellBar)

const registered = new WeakSet()

function offerGroup(bar) {
  if (registered.has(bar)) return
  registered.add(bar)
  bar.register(provider)
  //// Neoffice — the door talks to every person the shop offers its bar to, never switched off by `can_use_nora`: that flag is the store
  //// admin's entry (sidebar row, starters, Mod+I). A lone `Commera User` saw the shell's Nora button open nothing but a toast
  //// (the door refused to talk); Nora herself refuses what the person may not read. Nothing to withdraw: this keeps the door's default.
}

async function openBar() {
  const bar = await loadShellBar()
  if (!bar) {
    toast.error(__('Search could not open. Reload the page and try again.'))
    return
  }
  offerGroup(bar)
  if (!(await bar.open())) toast.error(__('Search could not open. Reload the page and try again.'))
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
