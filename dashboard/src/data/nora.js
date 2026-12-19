//// Neoffice — added file (no upstream equivalent): the dashboard's way into Nora's Quick Chat, the one the shared chrome
//// carries; her starters are sent in it as ordinary sentences, never through a route of their own.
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

// Opens the chat, and sends `prompt` in it when there is one. The first time, the chrome's own orb button loads the chat
// module and opens it; the sentence follows once the module is there.
export function openNora(prompt) {
  const chat = quickChat()
  if (chat) return prompt ? chat.ask(prompt) : chat.show()
  const orb = globalThis.document?.querySelector('.nc-nora')
  if (!orb) {
    console.warn('Nora: the Quick Chat is not loaded and the chrome has no Nora button to load it')
    return undefined
  }
  orb.click()
  if (!prompt) return undefined
  return chatWhenLoaded().then((loaded) => {
    if (loaded) loaded.ask(prompt)
    else console.warn('Nora: the Quick Chat did not load, so the sentence was not sent')
  })
}
