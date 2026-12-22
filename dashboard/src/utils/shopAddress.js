//// Neoffice — added file (no upstream equivalent).
// The shop whose domain serves the page being read answers: nothing has to be checked to know it.
export const servesThisPage = (shop, here = globalThis.location) =>
  Boolean(shop?.domain) && here?.protocol === 'https:' && here.hostname.replace(/^www\./, '') === shop.domain

export const domainStateOf = (shop, here) => (servesThisPage(shop, here) ? 'ok' : shop.domain_state)
