//// Neoffice — added file (no upstream equivalent): what the checkout does with a payment method, said the same way on the list
//// and in its window. A method left on whose account is gone is not offered (`accounts.list_ready`): it read « Offered ».
export const isConnected = (card) => !card.missing?.length
export const isOffered = (card) => Boolean(card.enabled) && isConnected(card)

// Paid on the spot: only an order collected in store can be. Switched on with no place to collect from, nobody is offered it, and
// nothing said so. `places` is how many the checkout offers, null while they are not read.
export const PICKUP = 'pay_at_pickup'
export const lacksPickupPlace = (card, places) => card.slug === PICKUP && isOffered(card) && places === 0

// What the buyer reads: the merchant's name, else ours. Until the rules are read, the brand.
export const getBuyerName = (card, rules) => rules?.name || rules?.first_name || card.label

// Whether one buyer can read this name twice: each gateway starts as « Credit Card », and the merchant names them as they like.
const meets = (one, other) => !one.length || !other.length || one.some((name) => other.includes(name))
export function sharesName(card, cards, rulesOf) {
  const own = rulesOf[card.slug]
  if (!own || !isOffered(card)) return false
  const read = (one) => getBuyerName(one, rulesOf[one.slug]).trim().toLowerCase()
  return cards.some((other) => {
    const rules = rulesOf[other.slug]
    if (!rules || other.slug === card.slug || !isOffered(other) || read(other) !== read(card)) return false
    return meets(own.shops, rules.shops) && meets(own.customer_groups, rules.customer_groups)
  })
}

// The cards in the order just chosen here, before the server's list is read again; one that it does not name keeps its place last.
export function putInOrder(cards, slugs) {
  const place = (card) => (slugs.includes(card.slug) ? slugs.indexOf(card.slug) : slugs.length)
  return [...cards].sort((one, other) => place(one) - place(other))
}

const listFields = (card) => card.groups.flatMap((group) => group.fields)
const RULES = ['custom_only_customer_group', 'only_customer_group'] // set above, with the shops

// Whether its keys are typed here: Stripe's are in Neoffice (`card.connection`), and its card then holds no field.
export const hasKeys = (card) => listFields(card).some((field) => field.is_secret)

// The fields of the modes that hold no secret (instructions, payment terms, ledger account) are shown in the window itself.
// A gateway's are behind « Keys and connection », all of them: shown here too, its public key was asked twice.
export const listOwnFields = (card) =>
  card.read_only || hasKeys(card) ? [] : listFields(card).filter((field) => !RULES.includes(field.fieldname))
