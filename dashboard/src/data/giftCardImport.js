// //// Neoffice — added file (no upstream equivalent). The import of gift cards, from the file to the result (design board 13).
import { computed, reactive } from 'vue'
import { newRequestKey } from './api'
import { errorMessage } from './errors'
import { cardsApi, cardsChanged } from './neoGiftCards'
import { __ } from './translation'

export const FIELDS = [
  { key: 'code', label: __('Code of the card'), needed: true },
  { key: 'amount', label: __('What is left on it'), needed: true },
  { key: 'valid_upto', label: __('Valid until', null, 'Gift card'), needed: false },
  { key: 'email', label: __('Email of the customer'), needed: false },
]
export const NO_COLUMN = 'none'
export const LOST = __('The last answer was lost: some cards may be made. Go on with the import to know.')

const begin = () => ({
  key: newRequestKey(),
  file: null,
  fileUrl: '',
  isReading: false,
  error: '',
  found: null,
  columns: {},
  unsure: [],
  sold: '',
  account: '',
  defaultEnd: '',
  isRunning: false,
  isUnanswered: false, // a call left and nothing came back: its cards may be made
  made: 0,
  left: [],
  next: 0,
  isDone: false,
})

// One flow a window: it starts afresh each time the window opens.
export function createCardImport() {
  const flow = reactive(begin())
  let turn = 0 // of the file and of its last reading: what comes back for an earlier one is dropped

  const sent = () => JSON.stringify(flow.columns)

  // Without `columns`, the server finds them by the titles of the file and says what it is not sure of.
  async function check(chosen = false) {
    const mine = ++turn
    flow.isReading = true
    flow.error = ''
    const { data, error } = await cardsApi.attempt('check_gift_card_file', { file_url: flow.fileUrl, columns: chosen ? sent() : undefined }, { quiet: true })
    if (mine !== turn) return
    flow.isReading = false
    if (error) return (flow.error = errorMessage(error))
    if (!chosen) {
      flow.columns = { ...data.columns }
      flow.unsure = data.unsure
      flow.defaultEnd = data.default_end ?? ''
      flow.account = data.accounts.length === 1 ? data.accounts[0].name : ''
    }
    flow.found = data
  }

  const remove = (file_url) => cardsApi.attempt('forget_gift_card_file', { file_url }, { quiet: true })
  // Another file, or the window left: nothing of this one goes on, and its list of codes leaves the server.
  function forget() {
    if (flow.fileUrl && !flow.isDone) remove(flow.fileUrl)
    turn++
    Object.assign(flow, begin())
  }

  // `send` uploads the file and gives its address. Left before the end, the file is taken back once it is there.
  async function choose(file, send) {
    forget()
    const mine = turn
    flow.file = file
    if (file.isEmpty) return (flow.error = __('The file is empty. It needs a line of titles, then one line for each card.'))
    flow.isReading = true
    try {
      const url = await send()
      if (mine !== turn) return remove(url)
      flow.fileUrl = url
      await check()
    } catch {
      if (mine !== turn) return
      flow.isReading = false
      flow.error = __('{0} did not upload. Check your connection, then try again.', [file.name])
    }
  }

  function setColumn(field, place) {
    const columns = { ...flow.columns }
    if (place === NO_COLUMN) delete columns[field]
    else columns[field] = Number(place)
    flow.columns = columns
    flow.unsure = flow.unsure.filter((key) => key !== field)
    const places = Object.values(columns)
    if (new Set(places).size < places.length) return (flow.error = __('Choose a different column for each thing.'))
    check(true)
  }

  // A few hundred at a time. Stopped by the network, it goes on where it was: the same key gets the answer that was lost.
  async function run() {
    flow.isRunning = true
    flow.error = ''
    // Nothing made and nothing lost: the choices may have changed since, so every line is asked again.
    if (!isBegun.value) Object.assign(flow, { next: 0, left: [] })
    while (flow.next !== null) {
      const asked = {
        file_url: flow.fileUrl,
        sold: flow.sold,
        columns: sent(),
        account: flow.sold === 'without' ? flow.account : undefined,
        default_end: flow.defaultEnd || undefined,
        start: flow.next,
      }
      const request_key = `${flow.key} ${JSON.stringify(asked)}`
      const { data, error } = await cardsApi.attempt('import_gift_cards', { ...asked, request_key }, { quiet: true })
      // The server refuses with a type of error, and has then made nothing.
      flow.isUnanswered = Boolean(error && !error.type)
      if (error) {
        flow.error = flow.isUnanswered ? LOST : errorMessage(error)
        break
      }
      flow.made += data.made
      flow.left.push(...data.left)
      flow.next = data.next
    }
    flow.isRunning = false
    flow.isDone = flow.next === null
    if (flow.made) cardsChanged()
  }

  // Cards are made, or may be: how they were sold cannot change any more.
  const isBegun = computed(() => flow.made > 0 || flow.isUnanswered)
  const rows = computed(() => flow.found?.rows ?? [])
  const wrong = computed(() => rows.value.filter((row) => row.error))
  // What two columns could be is asked too: left alone, the dates of a file would be lost without a word.
  const isMissing = (field) => flow.unsure.includes(field.key) || (field.needed && flow.columns[field.key] === undefined)
  const missing = computed(() => FIELDS.filter(isMissing))
  const toAnswer = computed(() => {
    if (!flow.sold) return __('Say whether these cards were sold with VAT.')
    if (flow.sold === 'without' && !flow.account) return __('Choose the account that holds the cards sold without VAT.')
    return ''
  })

  return { flow, rows, wrong, missing, isMissing, isBegun, toAnswer, choose, forget, setColumn, run }
}
