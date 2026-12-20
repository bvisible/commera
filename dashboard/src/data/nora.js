//// Neoffice — added file (no upstream equivalent): the dashboard's way to Nora, in the desk's own answering bar that nora's door
//// (nora_shell_bar.js) brings to this page; her starters are sent in it as ordinary sentences, never through a route of their own.
import { __ } from './translation.js'

export const NORA_NAME = 'Nora'

const CHAT_WAIT_MS = 8000
const CHAT_POLL_MS = 100

// Plain sentences Nora reads like any other: nothing here chooses a tool or a route for her.
export const NORA_STARTERS = [
  { id: 'discount', label: __('Create a discount'), prompt: __('Create a discount for me') },
  { id: 'parcels', label: __('Orders to ship'), prompt: __('Where are my parcels at?') },
  { id: 'restock', label: __('Plan a restock'), prompt: __('Plan a restock of my low-stock products') },
]

// The chat's public door (nora_quick_chat.js): present once the chrome's orb has loaded it.
const quickChat = () => globalThis.frappe?.ui?.NoraQuickChat

function chatWhenLoaded() {
  return new Promise((resolve) => {
    const started = Date.now()
    const timer = setInterval(() => {
      const chat = quickChat()
      if (chat || Date.now() - started > CHAT_WAIT_MS) {
        clearInterval(timer)
        resolve(chat)
      }
    }, CHAT_POLL_MS)
  })
}

// The rows ticked on a list page (the orders to ship), told to the chat as facts: « ces commandes » is names, never a guess.
// Kept here too: the chat loads only when asked, and takes the rows ticked before as it opens. A left page takes them back.
let ticked = null

export function declareSelection(doctype, names) {
  const list = Array.isArray(names) ? [...names] : []
  ticked = list.length ? { doctype, names: list } : null
  // Left on the page too: the orb of the chrome loads the chat only when the merchant asks, after the rows were ticked,
  // and a chat that did not exist then reads them here (nora_quick_chat.js, _publishedSelection).
  globalThis.neoPageSelection = ticked
  quickChat()?.setSelection?.(doctype, list)
}

function tellSelection(chat) {
  if (ticked) chat.setSelection?.(ticked.doctype, ticked.names)
}

// What the bar asks of the page when it needs the conversation and has not got it: the chrome's own orb loads the chat
// module (the whole chat, the bar included) and the call waits for it.
export function loadChatByPill() {
  const chat = quickChat()
  if (chat) return Promise.resolve(chat)
  const orb = globalThis.document?.querySelector('.nc-nora')
  if (!orb) {
    console.warn('Nora: the Quick Chat is not loaded and the chrome has no Nora button to load it')
    return Promise.resolve(undefined)
  }
  orb.click()
  return chatWhenLoaded()
}

// Opens Nora in the answering bar, and sends `prompt` in it when there is one. The door brings the bar and the conversation
// the first time; the sentence follows once they are there.
export function openNora(prompt) {
  const chat = quickChat()
  if (chat) {
    tellSelection(chat)
    return prompt ? chat.ask(prompt) : chat.show()
  }
  const bar = globalThis.nora?.shell_bar
  if (bar) return bar.openTalk(prompt)
  if (!globalThis.document?.querySelector('.nc-nora')) {
    console.warn('Nora: the Quick Chat is not loaded and the chrome has no Nora button to load it')
    return undefined
  }
  return loadChatByPill().then((loaded) => {
    if (loaded) {
      tellSelection(loaded)
      if (prompt) loaded.ask(prompt)
    } else console.warn('Nora: the Quick Chat did not load, so the sentence was not sent')
  })
}
