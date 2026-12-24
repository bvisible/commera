//// Neoffice — added file (no upstream equivalent)
// a figure next to the same one of the period before, in whole percents: null when that period had none, since a
// rise from nothing has no percentage.
export function changeSince(stat) {
  return stat?.previous ? Math.round(((stat.value - stat.previous) / stat.previous) * 100) : null
}

// the wash under a line takes the signal, the line stays ink (design system §6.25). The canvas reads no CSS variable: these are
// --signal-400 at 14 % and at 1 %, the same value on a light and on a dark page.
export const AREA_UNDER_THE_LINE = {
  echartOptions: {
    areaStyle: {
      opacity: 1,
      color: {
        type: 'linear',
        x: 0,
        y: 0,
        x2: 0,
        y2: 1,
        colorStops: [
          { offset: 0, color: 'rgba(245, 93, 26, 0.14)' },
          { offset: 1, color: 'rgba(245, 93, 26, 0.01)' },
        ],
      },
    },
  },
}
