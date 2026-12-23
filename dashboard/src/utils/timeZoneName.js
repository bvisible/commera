//// Neoffice — added file (no upstream equivalent): "Europe/Zurich" as a person says it, "Central European Time".
export function timeZoneName(zone, language) {
  if (!zone) return ''
  try {
    const parts = new Intl.DateTimeFormat([language, 'en'], {
      timeZone: zone,
      timeZoneName: 'longGeneric',
    }).formatToParts(new Date())
    return parts.find((part) => part.type === 'timeZoneName').value
  } catch {
    return zone
  }
}
