//// Neoffice — added file (no upstream equivalent).
//// What the window of a Swiss Post label works out from the server's answer (api/admin/swiss_post.py). The server prices the
//// label again before it makes it, and refuses one whose price is not the one shown here.

export const PARCEL = 'parcel'
export const STAMP = 'stamp'
export const OTHER = 'other'

/** The kilos typed in a field, « 1,4 » as well as « 1.4 »; 0 when it says no weight. */
export function readKilos(text) {
  const kilos = Number(String(text ?? '').trim().replace(',', '.'))
  return Number.isFinite(kilos) && kilos > 0 ? kilos : 0
}

/** The price step a weight falls in: the lightest one while there is no weight, null when the parcel is too heavy. */
export function tierOf(service, kilos) {
  return service?.tiers.find((tier) => kilos <= tier.up_to) ?? null
}

/** The buyer's own choice, else the first service. */
export const firstService = (services) => services.find((service) => service.chosen_by_buyer) ?? services[0] ?? null

/** What stays ticked when another service is chosen: it may not take the size or the options of the last one. */
export function keepAllowed(service, { size, options, instructions }) {
  const codes = (list) => list.map((entry) => entry.code)
  return {
    size: service.sizes.includes(size) ? size : service.sizes[0],
    options: options.filter((code) => codes(service.options).includes(code)),
    instructions: instructions.filter((code) => codes(service.instructions).includes(code)),
  }
}

const toCents = (amount) => Math.round(amount * 100)

/** The lines of the price: the service at its weight, then each option. Null when the service does not carry it. */
export function priceLines(service, kilos, options) {
  const tier = tierOf(service, kilos)
  if (!tier) return null
  const ticked = service.options.filter((option) => options.includes(option.code))
  return [
    { code: service.code, title: service.title, up_to: tier.up_to, amount: tier.price },
    ...ticked.map((option) => ({ code: option.code, title: option.label, amount: option.price })),
  ]
}

export const sumOf = (lines) => lines.reduce((sum, line) => sum + toCents(line.amount), 0) / 100

/** The stamps shown: the suggested ones in their order, then on demand every other one that carries the weight. */
export function shownStamps({ stamps, suggested }, kilos, showsAll, chosen) {
  const byCode = new Map(stamps.map((stamp) => [stamp.code, stamp]))
  const first = suggested.map((code) => byCode.get(code)).filter(Boolean)
  const others = stamps.filter((stamp) => !suggested.includes(stamp.code) && stamp.up_to >= kilos)
  return [...first, ...others.filter((stamp) => showsAll || stamp.code === chosen)]
}
