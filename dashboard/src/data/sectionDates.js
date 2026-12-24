//// Neoffice — added file (no upstream equivalent)
import { useNow } from '@vueuse/core'
import { bootValue } from './boot'
import { __ } from './translation'
import { sectionSchedule, timeInZone } from '../utils/sectionSchedule'

// A section with dates says where it stands, in the list and above its settings.
const SCHEDULE_LABELS = {
  planned: __('Planned', null, 'A section shown between two dates'),
  showing: __('Showing', null, 'A section shown between two dates'),
  ended: __('Ended', null, 'A section shown between two dates'),
}
const SCHEDULE_NOTES = {
  planned: __('Planned. The store does not show it yet.'),
  showing: __('Showing. Today is within its dates.'),
  ended: __('Ended. The store no longer shows it.'),
}
const CLOCK_MS = 30_000

/** `scheduleOf(schema, section)`: `{ label, note }` by the clock of the store, or null without a date. */
export function useSchedule() {
  const now = useNow({ interval: CLOCK_MS })
  return (schema, section) => {
    const place = sectionSchedule(schema, section, timeInZone(bootValue('system_time_zone', ''), now.value))
    return place && { label: SCHEDULE_LABELS[place], note: SCHEDULE_NOTES[place] }
  }
}
