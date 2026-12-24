//// Neoffice — added file (no upstream equivalent).
// Whether a shop is open (commera.api.admin.closure): one state, said the same way on Home, on its sheet and in the list.
import { language } from './boot.js'
import { __ } from './translation.js'

const part = (options) =>
  new Intl.DateTimeFormat([language, 'en'], { ...options, timeZone: 'UTC', calendar: 'gregory', numberingSystem: 'latn' })
const DAY = part({ day: 'numeric', month: 'long' })
const DAY_AND_YEAR = part({ day: 'numeric', month: 'long', year: 'numeric' })
const HOUR = part({ hour: 'numeric', minute: '2-digit' })
// Past that, the day and the month alone could be read as this year's.
const NEARLY_A_YEAR = 330 * 24 * 3600 * 1000

// The hour is the shop's: it is written as the server gives it, never moved to the clock of whoever reads.
const read = (ends) => new Date(`${String(ends).slice(0, 10)}T${String(ends).slice(11, 16) || '00:00'}:00Z`)
export const openingDay = (ends, now = Date.now()) => (read(ends) - now > NEARLY_A_YEAR ? DAY_AND_YEAR : DAY).format(read(ends))
export const openingHour = (ends) => HOUR.format(read(ends))

export const areAllClosed = ({ closed, shops = [] }) => closed?.by === 'every_shop' && shops.length > 1
export const isClosedByItsSite = (closed) => ['site_offline', 'site_maintenance'].includes(closed?.by)

export function closedPill(closed) {
  const label = closed.ends ? __('Closed until {0}', [openingDay(closed.ends)]) : __('Closed', null, 'A shop')
  return { label, tone: 'warn' }
}

// What a merchant reads under « Your shop is closed ».
export function describeClosing(closed) {
  if (closed.by === 'site_offline') return __('Your website is offline: its shop is closed with it. Put the website online to open the shop.')
  if (closed.by === 'site_maintenance') return __('Your website is in maintenance: its shop is closed with it. Put the website online to open the shop.')
  if (!closed.ends) return __('Visitors read your message instead of the products and the cart, until you open the shop again.')
  return __('It opens again by itself on {0} at {1}. Visitors read your message instead of the products and the cart.', [
    openingDay(closed.ends),
    openingHour(closed.ends),
  ])
}
