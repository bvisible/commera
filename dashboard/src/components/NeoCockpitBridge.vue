<!-- //// Neoffice — added file (no upstream equivalent).
//// Mounts the shared NeoCockpit React bundle (`/assets/neoffice_theme/js/lib/neocockpit.global.js`) inside the Vue
//// tree, as the LMS, CRM, Helpdesk and the other Vue apps of the fleet do: one fixed URL, so re-vendoring that single
//// file in the theme updates every app in one move. This copy follows the LMS's bridge line for line (the theme's
//// test_cockpit_boot reads the BUNDLE line of each bridge); only the comments below differ.
//// At the merge: kept whole, upstream has nothing to say about it. -->
<template>
  <div
    ref="host"
    class="neocockpit-host hidden sm:block h-full flex-shrink-0"
  />
</template>

<script setup>
/**
 * NeoCockpitBridge — mounts the shared Neoffice chrome (React IIFE bundle, React inlined: no dependency added to this
 * Vue app) in place of the native frappe-ui Sidebar. Everything the chrome offers (module switcher, NORA, mail,
 * notifications, help, Simple and Advanced modes, light and dark, the desk's language) comes from the component and
 * from the boot below; the dashboard only hands it its own menu (`contextNav`) and its identity (`surfaceApp`).
 *
 * Boot: fetched once from neoffice_theme.cockpit_boot.get_cockpit_boot, so no controller of this app changes.
 */
import { ref, onMounted, onUnmounted, watch } from "vue"
import { useMethodRead } from "../data/api"

const props = defineProps({
  /** {name, title, logo} — how this app appears in the module switcher */
  surfaceApp: { type: Object, required: true },
  /** [{label?, items: [{label, icon, route|onClick, active, badge}]}] */
  contextNav: { type: Array, default: () => [] },
  /** {label, sub, percent, onClick} — a small block pinned above the collapse toggle */
  contextFooter: { type: Object, default: null },
  /** SPA-internal navigation (vue-router push). /app/* falls back to a full page load. */
  navigate: { type: Function, required: true },
  /** Open the app's own search overlay from the cockpit search bar. */
  onSearch: { type: Function, default: null },
  /** Keyboard hint shown in the search bar (the app's native shortcut). */
  searchKbd: { type: String, default: "" },
  /** Which header utility icons to keep. null = all of them (cockpit default). */
  utilities: { type: Array, default: null },
})

const emit = defineEmits(["failed"])

const host = ref(null)
const BUNDLE = "/assets/neoffice_theme/js/lib/neocockpit.global.js"
let mounted = false

function bundleUrl() {
  // cache-bust with the server build version (the asset has no hash of its own)
  const v = window.frappe?.boot?.cockpit_bundle_version || window.frappe?.boot?.assets_version || "1"
  return `${BUNDLE}?v=${encodeURIComponent(v)}`
}

function loadBundle() {
  return new Promise((resolve, reject) => {
    if (window.NeoCockpit && window.NeoCockpit.mount) return resolve()
    const existing = document.querySelector(`script[src^="${BUNDLE}"]`)
    if (existing) {
      existing.addEventListener("load", () => resolve())
      existing.addEventListener("error", reject)
      return
    }
    const s = document.createElement("script")
    s.src = bundleUrl()
    s.onload = () => resolve()
    s.onerror = () => reject(new Error("neocockpit bundle failed to load"))
    document.head.appendChild(s)
  })
}

// The dashboard reads the backend through one door (data/api.js, enforced by scripts/check_repo_rules.py), the boot of the
// chrome included: a failure here is not a toast, the parent draws the native sidebar instead.
const readBoot = useMethodRead("neoffice_theme.cockpit_boot.get_cockpit_boot", { quiet: true, immediate: false })

async function loadBoot() {
  if (window.frappe?.boot?.app_data) return
  const boot = await readBoot.execute()
  if (!boot) throw new Error("cockpit boot fetch failed")
  window.frappe = window.frappe || {}
  window.frappe.boot = { ...(window.frappe.boot || {}), ...boot }
}

function render() {
  if (!host.value || !window.NeoCockpit?.mount) return
  // frame the whole app row: warm page bg + 8px gutter, siblings become
  // the floating rounded panel (cockpit.css .nc-frame-host, desktop only)
  host.value.parentElement?.classList.add("nc-frame-host")
  window.NeoCockpit.mount(host.value, {
    env: "spa",
    layout: "sidebar",
    surfaceApp: props.surfaceApp,
    utilities: props.utilities || undefined,
    // //// Neoffice — an app with no menu of its own is an entry of Neoffice's menu: the cockpit draws the spaces.
    contextNav: props.contextNav.length ? props.contextNav : undefined,
    contextFooter: props.contextFooter,
    onSearch: props.onSearch || undefined,
    searchKbd: props.searchKbd || undefined,
    onNavigate: (route) => {
      if (!route) return
      if (route.startsWith("/app") || route.startsWith("http")) {
        window.location.href = route
      } else {
        props.navigate(route)
      }
    },
  })
  mounted = true
}

onMounted(async () => {
  try {
    await loadBoot()
    if (window.frappe?.boot?.neoffice_cockpit_disable) throw new Error("the cockpit is switched off on this site")
    await loadBundle()
    render()
  } catch (e) {
    // Never break the host app over chrome: the parent falls back to the native sidebar when this says it failed.
    console.warn("[neocockpit] bridge failed, keeping native sidebar", e)
    emit("failed")
  }
})

// live updates: route changes (active flags) + badge/teams refreshes
watch(
  () => [props.contextNav, props.contextFooter],
  () => {
    if (mounted) render()
  },
  { deep: true }
)

onUnmounted(() => {
  if (host.value && window.NeoCockpit?.unmount) {
    host.value.parentElement?.classList.remove("nc-frame-host")
    window.NeoCockpit.unmount(host.value)
  }
})
</script>
