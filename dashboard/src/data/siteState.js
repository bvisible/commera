//// Neoffice — added file (no upstream equivalent).
// The state of the website that carries the shop: 'online', 'offline' or 'maintenance' (home.py get_site).
import { ref } from 'vue'
import { bootValue } from './boot'

export const siteState = ref(bootValue('site_state', 'online'))
