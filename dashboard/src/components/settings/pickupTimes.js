//// Neoffice — added file (no upstream equivalent).
// The hours of one pickup place, edited as rows { weekday, opens, closes }; commera/pickup_places.py checks and sorts them.

const FIRST = { opens: '09:00', closes: '18:00' }

export const periodsOf = (hours, weekday) => hours.filter((row) => row.weekday === weekday)

const replaceDay = (hours, weekday, periods) => [...hours.filter((row) => row.weekday !== weekday), ...periods]

export function setPeriod(hours, weekday, index, change) {
  return replaceDay(hours, weekday, periodsOf(hours, weekday).map((row, at) => (at === index ? { ...row, ...change } : row)))
}

export function removePeriod(hours, weekday, index) {
  return replaceDay(hours, weekday, periodsOf(hours, weekday).filter((_row, at) => at !== index))
}

/** A closed day opens as the day before it does (a week is typed once); a second period starts an hour after the first one ends. */
export function addPeriod(hours, weekday) {
  const own = periodsOf(hours, weekday)
  if (!own.length) {
    const last = hours.at(-1)
    const copied = last ? periodsOf(hours, last.weekday).map(({ opens, closes }) => ({ weekday, opens, closes })) : [{ weekday, ...FIRST }]
    return [...hours, ...copied]
  }
  const starts = Math.min(Number(own.at(-1).closes.slice(0, 2)) + 1, 22)
  const at = (hour) => `${String(hour).padStart(2, '0')}:00`
  return replaceDay(hours, weekday, [...own, { weekday, opens: at(starts), closes: at(Math.min(starts + 4, 23)) }])
}
