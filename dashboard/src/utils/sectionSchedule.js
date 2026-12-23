//// Neoffice — added file (no upstream equivalent)
// Where a section stands between the dates of its settings, as the store reads them (shop_themes/schedule.py).
const FROM = 'shows_from'
const UNTIL = 'shows_until'
const DAY_LENGTH = 'YYYY-MM-DD'.length

/** `moment` as the clock of `zone` says it, "YYYY-MM-DD HH:mm:ss": the stored dates compare to it as text. */
export function timeInZone(zone, moment = new Date()) {
  const options = { dateStyle: 'short', timeStyle: 'medium', ...(zone ? { timeZone: zone } : {}) }
  return new Intl.DateTimeFormat('sv-SE', options).format(moment)
}

/** 'planned', 'showing' or 'ended', or null for a section with no date. A last day with no hour counts whole. */
export function sectionSchedule(schema, section, now) {
  const dated = (schema?.settings ?? []).filter((setting) => setting.type === 'datetime').map((setting) => setting.id)
  const from = dated.includes(FROM) ? section?.settings?.[FROM] : ''
  const until = dated.includes(UNTIL) ? section?.settings?.[UNTIL] : ''
  if (!from && !until) return null
  if (until && (until.length === DAY_LENGTH ? now.slice(0, DAY_LENGTH) > until : now >= until)) return 'ended'
  return from && now < from ? 'planned' : 'showing'
}
