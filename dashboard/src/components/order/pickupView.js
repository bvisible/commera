//// Neoffice — added file (no upstream equivalent).
// An order its buyer collects in store: what the screens say of it, and what they send (orders/neo_pickup.py, orders/till.py).
import { count, statusTheme } from '../../data/format.js'
import { __ } from '../../data/translation.js'

export const CASH = 'cash'
export const TRANSFER = 'Bank transfer'
export const LATER = 'later'
export const AT_THE_COUNTER = [CASH, 'card', 'twint']

// Amber waits for the shop, green for the buyer, gray for nobody.
const THEMES = { to_fulfil: 'amber', partly_fulfilled: 'amber', delivery_note_drafted: 'green', delivered: 'gray' }

export const pickupTheme = (key) => THEMES[key] ?? statusTheme(key)

const dayOf = (date) => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86400000

/** How long an order has been ready: nothing for one of today. */
export function waitingText(since, now = new Date()) {
  const ready = since ? new Date(String(since).replace(' ', 'T')) : null
  if (!ready || Number.isNaN(ready.getTime())) return ''
  const days = dayOf(now) - dayOf(ready)
  if (days < 1) return ''
  return days === 1 ? __('yesterday', null, 'Store pickup') : __('{0} days', [count(days)])
}

/** Where a line to prepare stands: at the pickup place, and in the shop's other stocks when it lacks some there. */
export function stockText(stock) {
  if (!stock) return ''
  const elsewhere = stock.elsewhere.map(({ qty, label }) => __('{0}: {1}', [label, count(qty)], 'Stock of a place'))
  return [stock.place, __('{0} in stock', [count(stock.here)]), ...elsewhere].filter(Boolean).join(' · ')
}

export function methodOptions(others = []) {
  const labels = { [CASH]: __('Cash'), card: __('Card'), twint: 'TWINT' }
  return [...AT_THE_COUNTER.map((value) => ({ value, label: labels[value] })), ...others]
}

/** The till the window opens on: the only one, else the merchant's own, else none until one is chosen. */
export function firstSession(sessions = []) {
  if (sessions.length === 1) return sessions[0].name
  return sessions.find((session) => session.is_mine)?.name ?? ''
}

/** The till after the counter is read again: one that closed meanwhile is never replaced by another the merchant did not
 *  choose, nor is one taken for them once they were asked (`isAsked`). */
export function keepSession(sessions = [], chosen = '', isAsked = false) {
  if (!chosen) return isAsked ? '' : firstSession(sessions)
  return sessions.some((session) => session.name === chosen) ? chosen : ''
}

/**
 * How the money chosen in the window is booked: `session`, the till that counts it, `modes`, the modes of payment to
 * choose from, and `gap`, why no till counts it (`none`, `others`, `lacks`), or `choose` while one must be picked.
 */
export function planPayment(tills, { method, session }) {
  if (!AT_THE_COUNTER.includes(method)) return { session: '', modes: [], gap: '' }
  const sessions = tills?.sessions ?? []
  const companyModes = tills?.modes?.[method] ?? []
  const till = sessions.find((entry) => entry.name === session)
  if (till?.modes[method]?.length) return { session: till.name, modes: till.modes[method], gap: '' }
  if (till) return { session: '', modes: companyModes, gap: 'lacks' }
  if (sessions.length) return { session: '', modes: companyModes, gap: 'choose' }
  return { session: '', modes: companyModes, gap: tills?.others ? 'others' : 'none' }
}

/** Why no till counts this money: none is open, or only other people's (`others`, how many). */
export function noTillText(others = 0) {
  if (!others) return __('No open till: this amount will not be in the day of a till.')
  return others === 1
    ? __('The open till belongs to another account: this amount will not be in its day.')
    : __('{0} tills are open under other accounts: this amount will not be in their day.', [others])
}

/** What the server is told of the till: the one chosen, and those the window showed, so that one opened since is seen. */
export function tillParams(tills, plan, modeOfPayment) {
  return {
    mode_of_payment: (plan.modes.includes(modeOfPayment) ? modeOfPayment : plan.modes[0]) || undefined,
    till_session: plan.session || undefined,
    tills_shown: JSON.stringify((tills?.sessions ?? []).map((session) => session.name)),
  }
}
