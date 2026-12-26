//// Neoffice — added file (no upstream equivalent): upstream's router reloads a tab opened before an update when it changes
//// page. The two pieces App.vue loads by itself (the phone's shell, the first steps) stayed missing until a reload by hand.
import { defineAsyncComponent } from 'vue'

const GONE = /dynamically imported module|Importing a module script failed|Unable to preload CSS/
const RELOADED_AT = 'commera:missing-piece-reload'
const ONCE_IN = 60_000

/** Whether a reload would lose what was typed: a page's own guard says so, and an open window is never asked for less. */
export function holdsUnsavedWork(view = window) {
  const asked = new view.Event('beforeunload', { cancelable: true })
  view.dispatchEvent(asked)
  if (asked.defaultPrevented) return true
  return [...view.document.querySelectorAll('[role=dialog], [role=alertdialog]')].some((shown) => shown.getClientRects().length > 0)
}

async function tellToReload(view) {
  const { toast } = await import('frappe-ui')
  toast.info(__('Commera was updated'), {
    id: RELOADED_AT,
    duration: Infinity,
    description: __('Save your work, then reload the page.'),
    action: { label: __('Reload'), onClick: () => view.location.reload() },
  })
}

/**
 * The loader of a lazy piece of the screen. A piece an update took away reloads the page, once a minute at most and never
 * over unsaved work: the message says it then, and `fallback` stands in so that what was typed stays on the screen.
 */
export function pieceOfScreen(load, { fallback, view = globalThis.window, tell = tellToReload } = {}) {
  return async () => {
    try {
      return await load()
    } catch (error) {
      if (!GONE.test(error?.message)) throw error
      const last = Number(view.sessionStorage.getItem(RELOADED_AT))
      if (Date.now() - last > ONCE_IN && !holdsUnsavedWork(view)) {
        view.sessionStorage.setItem(RELOADED_AT, String(Date.now()))
        view.location.reload()
        return new Promise(() => {})
      }
      await tell(view)
      if (fallback) return fallback
      throw error
    }
  }
}

/** The lazy component of such a piece. */
export const lazyPiece = (load, fallback) => defineAsyncComponent(pieceOfScreen(load, { fallback }))
