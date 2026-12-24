//// Neoffice — added file (no upstream equivalent).
// A business account asked for: where it comes from and when, in the same words in the list, its window and the settings.
import { shortDate } from '../../data/format.js'
import { __ } from '../../data/translation.js'
import { whenTime } from '../order/fulfilmentView.js'

export const originOf = (origin) =>
  ({
    visitor: __('Visitor', null, 'Who asks for a business account'),
    link: __('Opening link', null, 'Who asks for a business account'),
    customer: __('Website customer', null, 'Who asks for a business account'),
  })[origin] ?? origin

const dayOf = (date) => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86400000

function recentText(iso, now) {
  const date = iso ? new Date(String(iso).replace(' ', 'T')) : null
  if (!date || Number.isNaN(date.getTime())) return ''
  // Read as of its own day, a date is a time.
  const time = whenTime(iso, date)
  return { 0: __('today, {0}', [time]), 1: __('yesterday, {0}', [time]) }[dayOf(now) - dayOf(date)] ?? ''
}

/** « today, 09:12 », « yesterday, 16:30 », then the day alone. */
export const receivedText = (iso, now = new Date()) => recentText(iso, now) || shortDate(iso)

/** The same in a sentence: a day takes its preposition, « today » has none. */
export function sayReceived(iso, now = new Date()) {
  const recent = recentText(iso, now)
  return recent ? __('received {0}', [recent], 'A business account request') : __('received on {0}', [shortDate(iso)], 'A business account request')
}
export function sayRefused(iso, now = new Date()) {
  const recent = recentText(iso, now)
  return recent ? __('refused {0}', [recent], 'A business account request') : __('refused on {0}', [shortDate(iso)], 'A business account request')
}

const REASONS = {
  name: () => __('same company name', null, 'A business account request'),
  tax: () => __('same VAT number', null, 'A business account request'),
  email: () => __('same e-mail address', null, 'A business account request'),
}
export const reasonsText = (reasons) => reasons.map((reason) => REASONS[reason]?.() ?? reason).join(', ')

/** What the group gives, under its price list. A group that pays before the order leaves has nothing to say of an invoice. */
export function termsText(group) {
  const first = group.first_order === 'transfer_first' ? __('first order by bank transfer, then on an invoice') : __('on an invoice from the first order')
  return group.terms ? [group.terms, group.first_order && first].filter(Boolean).join(' · ') : __('No order on an invoice for this group.')
}
