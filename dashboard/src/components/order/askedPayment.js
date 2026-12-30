//// Neoffice — added file (no upstream equivalent). Upstream's payment window always starts on cash: the transfer a buyer
//// had announced at the checkout was booked in the till by a merchant who changed nothing.
const TRANSFERS = ['Transfer Before Shipping', 'On Account']

/** The method the window starts on: how the buyer said they would pay. */
export const startingMethod = (order) => (TRANSFERS.includes(order.payment_mode) ? 'Bank transfer' : 'Cash')
