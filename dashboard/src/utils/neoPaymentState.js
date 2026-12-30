//// Neoffice — added file (no upstream equivalent): what the checkout does with a payment method, said the same way on the list
//// and in its window. A method left on whose account is gone is not offered (`accounts.list_ready`): it read « Offered ».
export const isConnected = (card) => !card.missing?.length
export const isOffered = (card) => Boolean(card.enabled) && isConnected(card)

const listFields = (card) => card.groups.flatMap((group) => group.fields)
const RULES = ['custom_only_customer_group', 'only_customer_group'] // set above, with the shops

// Whether its keys are typed here: Stripe's are in Neoffice (`card.connection`), and its card then holds no field.
export const hasKeys = (card) => listFields(card).some((field) => field.is_secret)

// The fields of the modes that hold no secret (instructions, payment terms, ledger account) are shown in the window itself.
// A gateway's are behind « Keys and connection », all of them: shown here too, its public key was asked twice.
export const listOwnFields = (card) =>
  card.read_only || hasKeys(card) ? [] : listFields(card).filter((field) => !RULES.includes(field.fieldname))
