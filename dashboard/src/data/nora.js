//// Neoffice — added file (no upstream equivalent): the dashboard's way to Nora, in the desk's own answering bar that nora's door
//// (nora_shell_bar.js) brings to this page; her starters are sent in it as ordinary sentences, never through a route of their own.
import { __ } from './translation.js'

export const NORA_NAME = 'Nora'

// Plain sentences Nora reads like any other: nothing here chooses a tool or a route for her.
export const NORA_STARTERS = [
  { id: 'discount', label: __('Create a discount'), prompt: __('Create a discount for me') },
  { id: 'parcels', label: __('Orders to ship'), prompt: __('Where are my parcels at?') },
  { id: 'restock', label: __('Plan a restock'), prompt: __('Plan a restock of my low-stock products') },
]

// The chat's public door (nora_quick_chat.js): present once the door has loaded her conversation. A live chat is told the rows
// as they are ticked; one that does not exist yet reads them from `neoPageSelection`, left on the page below.
const quickChat = () => globalThis.frappe?.ui?.NoraQuickChat

// The rows ticked on a list page (the orders to ship), told to the chat as facts: « ces commandes » is names, never a guess.
// Kept on the page too: the conversation loads only when asked, after the rows were ticked, and reads them there
// (nora_quick_chat.js, _publishedSelection). A left page takes them back.
export function declareSelection(doctype, names) {
  const list = Array.isArray(names) ? [...names] : []
  globalThis.neoPageSelection = list.length ? { doctype, names: list } : null
  quickChat()?.setSelection?.(doctype, list)
}

// How a press that comes before the door is on the page asks for it: `ShellSearch` loads the door once the page has settled
// and hands its loader here (shellBar.js); this file does not import it, which reads the dashboard's api layer.
let doorLoader = null
export const setDoorLoader = (load) => {
  doorLoader = typeof load === 'function' ? load : null
}

// Opens Nora in the answering bar, and sends `prompt` in it when there is one. nora's door is the one loader of the bar and of
// her conversation: this only calls it (and asks for it when the page has not got it yet). The ticked rows reach her by
// `neoPageSelection`, whoever loaded her.
export function openNora(prompt) {
  const bar = globalThis.nora?.shell_bar
  if (bar) return bar.openTalk(prompt)
  const opened = (door) => {
    if (door) return door.openTalk(prompt)
    console.warn('Nora: the answering bar did not load, so Nora did not open')
    return undefined
  }
  return doorLoader ? doorLoader().then(opened) : opened(null)
}
