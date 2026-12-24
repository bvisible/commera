//// Neoffice — added file (no upstream equivalent).
// Frappe keeps one dictionary for the whole site: the bare word « Open » reads « Ouvert », another app's status, where
// this dashboard means the verb of a button. Each word below carries the context its translation is filed under, so that
// upstream's screens go on saying `__('Open')`. A word with two meanings here stays out and says its context on the screen.
const CONTEXTS = {}
const __ = (word, _replacements, context) => (CONTEXTS[word] = context)

// Written as calls: the extractor of the translations reads them too.
__('1 item', null, 'Lines of a quote')
__('{0} items', null, 'Lines of a quote')
__('Breakdown', null, 'The amounts of an order')
__('Change', null, 'Edit a choice')
__('Clear', null, 'A selection')
__('Committed', null, 'Stock kept for orders')
__('Contents', null, 'What a parcel holds')
__('Cover', null, 'The first photo of a product')
__('Delivery time', null, 'How long a delivery takes')
__('Fixed amount', null, 'A discount')
__('Free', null, 'Price')
__('Label', null, 'The words of a menu entry')
__('Lapsed', null, 'A customer who no longer orders')
__('Live', null, 'Shown in the shop')
__('Markup', null, 'What the shop adds to a price')
__('Offline', null, 'A delivery without a carrier')
__('Open', null, 'Button')
__('Optional', null, 'A field')
__('Order', null, 'A customer order')
__('Paid in full', null, 'State of an order')
__('Repeat', null, 'A customer who came back')
__('Returned', null, 'A parcel')
__('Revert', null, 'Put back what was there')
__('Send to', null, 'Who receives an e-mail')
__('Solid', null, 'A colour without a pattern')
__('Track', null, 'A parcel')
__('Unfulfilled', null, 'An order')

// The merchant works in Neoffice: upstream's name for the ERP is not a word they know. French elides before a vowel only.
export const sayNeoffice = (text) =>
  typeof text === 'string' ? text.replace(/\b(d|qu)['’]ERPNext/gi, (_match, word) => `${word}e Neoffice`).replaceAll('ERPNext', 'Neoffice') : text

/** `translate` with the meaning each word has in this dashboard; a context said on the screen wins. */
export function withMeanings(translate) {
  return (text, replacements, context) =>
    sayNeoffice(translate(text, replacements, context || (Object.hasOwn(CONTEXTS, text) ? CONTEXTS[text] : undefined)))
}
