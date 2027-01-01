import { bootValue, canUseAutomations } from '../data/boot.js' // //// Neoffice — the Categories page, and the automation engine
import { __ } from '../data/translation.js'
import { moduleIcon } from './moduleIcons.js'

// The three reports. Home carries a live store's headline numbers, so none of
// them repeats them: each answers a question Home deliberately does not.
//// Neoffice — upstream made the reports Insights dashboards: they stay this dashboard's own three screens.
export const REPORTS = [
  { label: __('Revenue'), icon: moduleIcon('revenue'), to: '/analytics/revenue', keywords: ['report', 'sales', 'refunds'] },
  { label: __('Inventory report'), icon: moduleIcon('inventory'), to: '/analytics/inventory', keywords: ['report', 'stock', 'dead stock', 'cover'] },
  //// Neoffice — « Storefront report »: in French its row read « Boutique », as the menu entry it unfolds under.
  { label: __('Storefront report'), icon: moduleIcon('storefront'), to: '/analytics/storefront', keywords: ['report', 'sessions', 'funnel', 'traffic', 'visitors'] },
]

// //// Neoffice — where the Categories page is, the words « category » lead there, not to the collections.
function collectionWords(words) {
  return bootValue('neoffice_theme', false) ? words.filter((word) => !word.startsWith('categor')) : words
}

export const NAV_ITEMS = {
  home: { label: __('Home'), icon: moduleIcon('home'), to: '/', keywords: ['overview', 'dashboard'] },
  orders: { label: __('Orders'), icon: moduleIcon('orders'), to: '/orders', keywords: ['sales', 'fulfil', 'shipments'] },
  quotes: {
    label: __('Quotes'),
    icon: moduleIcon('quotes'),
    to: '/quotes',
    keywords: ['b2b', 'rfq', 'quotation', 'wholesale', 'quote'],
  },
  customers: { label: __('Customers'), icon: moduleIcon('customers'), to: '/customers', keywords: ['people', 'buyers', 'shoppers'] },
  discounts: { label: __('Discounts'), icon: moduleIcon('discounts'), to: '/discounts', keywords: ['coupon', 'code', 'promo', 'offer'] },
  giftCards: {
    label: __('Gift cards'),
    icon: moduleIcon('gift-cards'),
    to: '/gift-cards',
    keywords: ['gift card', 'gift cards', 'voucher', 'store credit', 'balance'],
  },
  automations: {
    label: __('Automations'),
    icon: moduleIcon('automations'),
    to: '/automations',
    keywords: ['workflow', 'flow', 'automation', 'abandoned checkout', 'trigger', 'rule'],
  },
  // A parent with children is a disclosure, not a destination: /analytics
  // itself holds nothing, so opening it lands on the first report.
  analytics: { label: __('Analytics'), icon: moduleIcon('analytics'), to: '/analytics', children: REPORTS }, //// Neoffice — see REPORTS
  products: { label: __('Products'), icon: moduleIcon('products'), to: '/products', keywords: ['catalogue', 'catalog', 'items'] },
  stock: { label: __('Stock'), icon: moduleIcon('stock'), to: '/inventory', keywords: ['inventory', 'warehouse', 'add stock', 'receive', 'inward', 'grn'] },
  // //// Neoffice — the ERP's category tree (pages/Categories.vue).
  categories: { label: __('Categories'), icon: moduleIcon('categories'), to: '/categories', keywords: ['category', 'tree'] },
  collections: { label: __('Collections'), icon: moduleIcon('collections'), to: '/collections', keywords: collectionWords(['category', 'categories', 'group']) },
  attributes: { label: __('Options'), icon: moduleIcon('options'), to: '/attributes', keywords: ['attribute', 'variant', 'option', 'size', 'colour', 'color'] },
  theme: { label: __('Themes'), icon: moduleIcon('themes'), to: '/storefront/theme', keywords: ['design', 'brand', 'template', 'look'] },
  // //// Neoffice — « Menus » opens the site editor: the same menus here and in Builder.
  navigation: { label: __('Menus'), icon: moduleIcon('menus'), to: '/storefront/site/menus', keywords: ['menu', 'navigation', 'header', 'footer', 'links'] },
  // //// Neoffice — « Info pages » opens the site editor: the same pages here and in Builder.
  pages: { label: __('Info pages'), icon: moduleIcon('pages'), to: '/storefront/site/pages', keywords: ['about', 'policy', 'returns', 'terms', 'privacy', 'content'] },
  translations: { label: __('Translations'), icon: moduleIcon('translations'), to: '/storefront/translations', keywords: ['translate', 'language', 'arabic', 'localize', 'rtl'] },
  reviews: { label: __('Reviews'), icon: moduleIcon('reviews'), to: '/reviews', keywords: ['ratings', 'feedback', 'testimonials', 'approve'] },
  // //// Neoffice — what visitors ask about the products (pages/Questions.vue).
  questions: { label: __('Questions'), icon: moduleIcon('questions'), to: '/questions', keywords: ['ask', 'answer', 'message', 'visitor'] },
}

// //// Neoffice — only where neoffice_theme is (commera/www/commera.py says so on the boot): it carries the tree.
const categoryItems = bootValue('neoffice_theme', false) ? [NAV_ITEMS.categories] : []
// //// Neoffice — there too: the questions are messages of its site, which only who runs the shop reads.
const questionItems = bootValue('neoffice_theme', false) && bootValue('is_admin', false) ? [NAV_ITEMS.questions] : []

// //// Neoffice — our order, not upstream's groups (Selling, Marketing): the pages of every day first, then the catalogue, then the
// //// online store with what visitors write. No automations where Frappe has no automation engine (Frappe 15).
export const CORE_SECTIONS = [
  {
    id: 'primary',
    items: [
      NAV_ITEMS.home,
      NAV_ITEMS.orders,
      NAV_ITEMS.quotes,
      NAV_ITEMS.customers,
      NAV_ITEMS.discounts,
      ...(canUseAutomations ? [NAV_ITEMS.automations] : []),
      NAV_ITEMS.analytics,
    ],
  },
  {
    id: 'catalog',
    label: __('Catalog'),
    // //// Neoffice — the categories (where neoffice_theme is) after the stock, and the gift cards: products the shop sells.
    items: [NAV_ITEMS.products, NAV_ITEMS.stock, ...categoryItems, NAV_ITEMS.collections, NAV_ITEMS.attributes, NAV_ITEMS.giftCards],
  },
  {
    id: 'storefront',
    //// Neoffice — « Boutique en ligne » (msgctxt): the bare word is « Boutique », which names each shop of the settings.
    label: __('Storefront', null, 'Menu section'),
    items: [NAV_ITEMS.theme, NAV_ITEMS.navigation, NAV_ITEMS.pages, NAV_ITEMS.translations, NAV_ITEMS.reviews, ...questionItems],
  },
]
