//// Neoffice — added file (no upstream equivalent)

/** The order as its parcel reads it: to the name and the phone typed for the delivery, when they are not the customer's. */
export const addressedTo = (order) =>
  order && {
    ...order,
    customer: order.recipient || order.customer,
    phone: order.recipient_phone || order.phone,
  }
