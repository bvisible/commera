//// Neoffice — added file (no upstream equivalent). What the returns settings say and accept (NeoReturnSettings.vue).
import { __ } from '../../data/translation.js'

// The list with the new reason, or null when it says nothing new.
export function addReason(reasons, typed) {
  const label = String(typed ?? '').trim().replace(/\s+/g, ' ')
  const known = reasons.some((row) => row.toLocaleLowerCase() === label.toLocaleLowerCase())
  return label && !known ? [...reasons, label] : null
}

export function saveAnswerFor(patch) {
  if ('reasons' in patch) return __('Reasons saved')
  if ('accepts' in patch) return patch.accepts ? __('Your customers can ask for a return') : __('Online returns are off')
  return __('Time to return saved')
}
