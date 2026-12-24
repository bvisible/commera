//// Neoffice — added file (no upstream equivalent).
// What closes the shop, if anything does: the server's answer (commera.api.admin.closure.get_closure), and until Home
// has read it, what the page came with.
import { ref } from 'vue'
import { bootValue, canPublish } from './boot'

export const shopClosure = ref({ closed: bootValue('shop_closed', null), can_change: canPublish, shops: [] })
