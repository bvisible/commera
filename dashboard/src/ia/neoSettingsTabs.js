//// Neoffice — added file (no upstream equivalent): the parts of the settings upstream has not, listed in settings.js.
import { __ } from '../data/translation'

// Upstream's parts that are written in settings.js and never offered: accounts, passwords and who may enter are Neoffice's;
// « About » leads to upstream's own site and issues, Commera Cloud to its own service.
export const NOT_OFFERED = ['profile', 'users', 'about', 'commera-cloud']

// What customers may send back, and how.
export const RETURNS = {
  value: 'returns',
  group: 'selling',
  label: __('Returns'),
  icon: 'lucide-rotate-ccw',
  keywords: ['return', 'returns', 'return window', 'return period', 'exchange', 'reason', 'return label', 'bring back'],
}

// The store and supplier stocks.
export const STOCK = {
  value: 'stock',
  group: 'selling',
  label: __('Stock and sources'),
  icon: 'lucide-warehouse',
  keywords: ['stock', 'supplier', 'warehouse', 'source', 'delivery delay', 'inventory', 'dropshipping'],
}

// The points and the gift card (NeoLoyaltySettings, NeoGiftCardSettings).
export const LOYALTY = {
  value: 'loyalty',
  group: 'selling',
  label: __('Loyalty', null, 'Settings part'),
  icon: 'lucide-award',
  keywords: ['loyalty', 'points', 'rewards', 'levels', 'tiers', 'gauge'],
}

export const GIFT_CARDS = {
  value: 'gift-cards',
  group: 'selling',
  label: __('Gift cards'),
  icon: 'lucide-gift',
  keywords: ['gift card', 'voucher', 'balance', 'model', 'drawing'],
}
