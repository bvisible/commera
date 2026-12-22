//// Neoffice — added file (no upstream equivalent).
// Which shops sell which products (commera.api.admin.shop_listings): the product's own block, the window over the ticked
// products and the products list.
import { createAdminCaller } from './adminCaller'

const { attempt } = createAdminCaller('shop_listings.')

// The error comes back for the window or the card that asked: it is said there, not in a toast.
export const callListings = (method, params) => attempt(method, params, { quiet: true })
