import { __ } from './translation.js'

//// Neoffice — what Chrome, Firefox and Safari say of a request that reached nobody, in English and in their own terms.
const UNREACHED = /^(Failed to fetch|NetworkError when attempting to fetch resource\.?|Load failed)$/

// Frappe prefixes every thrown message with its exception class, which is for
// a traceback, not for a shop owner.
export function errorMessage(error, fallback = __('Something went wrong')) {
  // Frappe marks up method names with <strong>, which a screen renders as text rather than as bold.
  const message = error?.message
    ?.replace(/^\s*[A-Za-z]*Error:\s*/, '')
    .replace(/<[^>]+>/g, '')
    //// Neoffice — Frappe 16 sends « &nbsp; » before a French colon. « &lt; » stays: a toast draws HTML
    .replace(/&nbsp;/g, '\u00a0')
    .replace(/&amp;/g, '&')
    .trim()
  // An unexpected server failure arrives as "ConnectionError (Traceback)": the class name of a crash,
  // which tells a shop owner nothing. The fallback says it plainly; the traceback stays in the logs.
  //// Neoffice — it also arrives as the bare name (« DataError », a text longer than its column).
  if (UNREACHED.test(message)) return __('Could not reach the store. Check your connection and try again.') //// Neoffice
  if (!message || /\(Traceback\)\s*$/.test(message) || /^\w*(Error|Exception)$/.test(message)) return fallback
  return message
}

// The server refuses a save made over changes the screen never loaded with Frappe's
// TimestampMismatchError, so the screen reloads instead of retrying the same stale state.
export function isStaleWrite(error) {
  return error?.type === 'TimestampMismatchError' || /^\s*TimestampMismatchError\b/.test(error?.message ?? '')
}
