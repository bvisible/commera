//// Neoffice — added file (no upstream equivalent): what the takeover of the former shop leaves to do, or does not bring over
//// (webshop_catalog/left_behind.py), said in its window before it and on Home after it.
import { ref } from 'vue'
import { __ } from './translation.js'

// The window of Home's card.
export const isLeftBehindOpen = ref(false)

const asks = (line) => line.to_do

export const titleLeftBehind = (lines) => (lines.some(asks) ? __('Finish bringing your shop over') : __('What was not brought over'))

// What asks for something first.
export const groupLeftBehind = (lines) =>
  [
    { title: __('Left for you to do'), lines: lines.filter(asks) },
    { title: __('Not brought over'), lines: lines.filter((line) => !asks(line)) },
  ].filter((group) => group.lines.length)

// The settings part where a line is settled; a way to pay opens in its own window, on its keys when it lacks them.
export const settlingRoute = ({ tab, method, needs_keys: needsKeys }) => ({
  path: `/settings/${tab}`,
  query: { ...(method && { method }), ...(needsKeys && { keys: 1 }) },
})
