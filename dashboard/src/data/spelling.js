//// Neoffice — added file (no upstream equivalent): a name typed in the page is found in every way it is written, as the server
//// finds it (commera/search/spellings.py): by neoffice_theme's own script, loaded by app.js; letter for letter without it.
export function finder(search) {
  const rule = globalThis.neoffice?.spellings
  if (rule) return rule.finder(search)
  const words = search.toLocaleLowerCase().split(/\s+/).filter(Boolean)
  return (...texts) => {
    const text = texts.filter(Boolean).join(' ').toLocaleLowerCase()
    return words.every((word) => text.includes(word))
  }
}
