import { ref } from 'vue'
import { bootValue } from './boot'

export const isStorefrontPublished = ref(bootValue('storefront_published', false))
//// Neoffice — the state of the website that carries the shop: 'online', 'offline' or 'maintenance' (home.py get_site)
export const siteState = ref(bootValue('site_state', 'online'))
