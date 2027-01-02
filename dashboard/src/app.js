import { createApp } from 'vue'
import { FrappeUI, frappeRequest, setConfig, useColorScheme } from 'frappe-ui'
import { router } from './router'
import { chartFigure, symbolFor } from './data/format' //// Neoffice
import { applyDocumentDirection } from './data/boot'
import { __, translation } from './data/translation'
import { loadNeofficeTheme } from './utils/neofficeChrome' //// Neoffice
import './data/dateLocale' //// Neoffice — relative and long dates in the user's language
import { scrollFade } from './utils/scrollFade'
//// Neoffice — './telemetry' is not installed, see below
import { getSocket } from './socket'
import './style.css'
import App from './App.vue'

// Restores the saved light/dark preference before the first paint. Settings →
// Appearance writes it; this reads it back.
useColorScheme()

//// Neoffice — frappe-ui keeps a fixed room before a prefixed amount: a currency code such as "CHF" is wider.
document.documentElement.toggleAttribute('data-wide-currency', symbolFor().length > 2)

//// Neoffice — neoffice_theme repaints frappe-ui's blue scale with the Neoffice signal, where it is installed.
loadNeofficeTheme()

// The session's language/direction rides the boot payload (see data/boot.js)
// rather than being guessed from the browser, same as the rest of the shell.
applyDocumentDirection()

// The shared Frappe components read through frappe-ui resources, which need Frappe's request format.
setConfig('resourceFetcher', frappeRequest)
// The shared components translate through Frappe's global `__`, as Desk pages do.
globalThis.__ = __
//// Neoffice — frappe-ui's charts write their figures through it (sharedWords.js)
globalThis.chartFigure = chartFigure

const app = createApp(App)
app.config.globalProperties.$socket = getSocket()
app.use(router)
app.use(FrappeUI)
app.use(translation)
//// Neoffice — no installTelemetry(app, router): even switched off, it runs a script of Frappe Cloud in every page.
app.directive('scroll-fade', scrollFade)
app.mount('#app')
