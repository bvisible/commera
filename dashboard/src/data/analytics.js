// Each report route and the Insights dashboard Commera ships for it (commera_ecommerce/insights_workbook).
export const INSIGHTS_DASHBOARDS = {
  sales: 'commera-sales',
  storefront: 'commera-storefront',
  inventory: 'commera-inventory',
  customers: 'commera-customers',
}

// The reports Commera also draws itself, for a store without Insights. The rest need the app.
export const BUILT_IN_REPORTS = ['sales', 'storefront']

export const REPORT_RANGES = {
  'Last 7 days': { days: 7 },
  'Last 30 days': { days: 30 },
  'Last 12 months': { months: 12 },
  'Last 36 months': { months: 36 },
}

export function reportParams(range) {
  return Object.hasOwn(REPORT_RANGES, range) ? REPORT_RANGES[range] : REPORT_RANGES['Last 12 months']
}

// The refunded part of a period's order value, as a percent with one decimal.
export function refundShare({ revenue, refunds }) {
  return revenue?.value ? Math.round((refunds.value / revenue.value) * 1000) / 10 : 0
}

// The island reports its actions (refresh, open in Insights) for the host to draw. An `href` one leaves Commera.
export function toMenuOptions(actions) {
  return actions.map(({ label, icon, href, onClick }) => ({
    label,
    icon: icon ? `lucide-${icon}` : undefined,
    onClick: href ? () => window.open(href, '_blank', 'noopener') : onClick,
  }))
}

// A store with no orders still answers with a full row per month, every figure zero,
// so emptiness means "no value anywhere in the series", not "no rows".
export function hasValues(rows, ...fields) {
  return rows.some((row) => fields.some((field) => Number(row[field]) > 0))
}

//// Neoffice — a figure next to the same one of the period before, in whole percents: null when that period had none, since a
// rise from nothing has no percentage.
export function changeSince(stat) {
  return stat?.previous ? Math.round(((stat.value - stat.previous) / stat.previous) * 100) : null
}

//// Neoffice — the wash under a line takes the signal, the line stays ink (design system §6.25). The canvas reads no CSS variable: these are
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
