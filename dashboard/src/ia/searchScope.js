// //// Neoffice — added file (no upstream equivalent)
// What the shell's bar offers a person. The field and ⌘K are on every page of the shell, so the bar answers every person: the
// shop's reads, the create commands and the settings are the store admin's, and a person without those rights (an employee who
// only has a plugin page, or none yet) gets the pages they reach and the appearance.

const nothing = async () => null

// The shop's four reads, or none for a person who is not the store admin: the endpoints are the admin's, a call refused for
// sure is a request for nothing.
export function shopReads(isAdmin, reads) {
  return isAdmin ? reads : { products: nothing, orders: nothing, customers: nothing, collections: nothing }
}

// The commands the bar matches against what is typed, in the order the bar has always listed them. `hasQuotes`: the page
// Quotes is offered while its row is in the menu, and no other time (AppShell.vue).
export function offeredCommands({ isAdmin, hasQuotes, goTo, create, appearance, settings, plugins }) {
  const pages = goTo.filter((command) => command.to !== '/quotes' || hasQuotes)
  return isAdmin ? [...pages, ...create, ...appearance, ...settings, ...plugins] : [...pages, ...appearance, ...plugins]
}
