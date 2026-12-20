//// Neoffice — added file (no upstream equivalent): loads nora's door to the desk's answering bar (nora_shell_bar.js) on the shop's
//// pages and hands its group to it. nora names the files and their versions (nora.api.spa_assets.shell_bar_assets), never this
//// app; the door then asks nora for the bar itself (nora.api.spa_assets.desk_bar_assets) when the bar is first wanted.
import { effectScope } from 'vue'
import { useMethodRead } from './api.js'
import { canUseNora } from './boot.js'

// A file nora serves for its own pages and nothing else: the list is data from a server, never a way to load any script.
const NORA_ASSET = /^\/assets\/nora\/[A-Za-z0-9_\-./]+(\?v=\d+)?$/
const READY_EVENT = 'nora-shell-bar-ready'

let loading = null

export const shellBar = () => globalThis.nora?.shell_bar

function addSheet(href) {
  if (document.querySelector(`link[href="${href}"]`)) return
  const link = document.createElement('link')
  link.rel = 'stylesheet'
  link.href = href
  document.head.appendChild(link)
}

const addScript = (src) =>
  new Promise((resolve, reject) => {
    const script = document.createElement('script')
    script.src = src
    script.onload = () => resolve()
    script.onerror = () => reject(new Error(`failed: ${src}`))
    document.head.appendChild(script)
  })

async function askFiles() {
  const read = effectScope(true).run(() =>
    useMethodRead('nora.api.spa_assets.shell_bar_assets', { quiet: true, immediate: false }),
  )
  const files = await read.execute()
  const lists = [files?.css, files?.js]
  const all = lists.every(Array.isArray) ? [...files.css, ...files.js] : []
  if (!files?.js?.length || !all.every((url) => typeof url === 'string' && NORA_ASSET.test(url) && !url.includes('..'))) {
    throw new Error('nora gave no files for its search bar')
  }
  return files
}

// Resolves to the bar once it is on the page; a load that failed is tried again at the next call (a restarting site
// answers 502 for a few seconds).
export function loadShellBar() {
  if (shellBar()) return Promise.resolve(shellBar())
  loading ??= (async () => {
    const files = await askFiles()
    files.css.forEach(addSheet)
    for (const src of files.js) await addScript(src)
    return shellBar()
  })().catch((error) => {
    loading = null
    console.warn('Nora: the search bar did not load', error)
    return null
  })
  return loading
}

// `callback(bar)` runs once the door is on the page, whoever loaded it (this file, or the cockpit's Nora button, which loads
// the door too). The door is the one loader of the bar and of her conversation: nothing else of nora's is loaded here.
export function whenShellBar(callback) {
  if (shellBar()) return callback(shellBar())
  document.addEventListener(READY_EVENT, () => callback(shellBar()), { once: true })
  return undefined
}

// Where Nora is not offered (`can_use_nora` off) the bar only searches.
export function configureShellBar(bar) {
  bar.configure({ talk: canUseNora })
}
