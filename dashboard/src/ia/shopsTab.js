//// Neoffice — added file (no upstream equivalent).
import { bootValue } from '../data/boot.js'
import { __ } from '../data/translation.js'

// The shops are the website profiles of neoffice_theme: on a site without it there is no such screen.
export const hasShops = bootValue('neoffice_theme', false)

export const shopsTabs = hasShops
  ? [
      {
        value: 'shops',
        group: 'store',
        label: __('Shops'),
        icon: 'lucide-store',
        keywords: ['shop', 'shops', 'domain', 'website', 'b2b', 'price list', 'catalogue', 'maintenance'],
      },
    ]
  : []
