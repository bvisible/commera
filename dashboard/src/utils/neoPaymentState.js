//// Neoffice — added file (no upstream equivalent): what the checkout does with a payment method, said the same way on the list
//// and in its window. A method left on whose account is gone is not offered (`accounts.list_ready`): it read « Offered ».
export const isConnected = (card) => !card.missing?.length
export const isOffered = (card) => Boolean(card.enabled) && isConnected(card)
