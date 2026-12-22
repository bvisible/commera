//// Neoffice — added file (no upstream equivalent).
// The tabs of the shop's head (design board 07c, readme §6.13): one name, « Boutique », and the screens of the shop as its
// tabs. A page that is a tab gets the head from AppPageHeader; a detail page (an order, a product) keeps its back arrow.
import { b2bEnabled, bootValue } from '../data/boot'
import { __ } from '../data/translation'

// `routes`: the route names the tab stays lit for, so a detail page under a tab does not leave the head unlit.
const TABS = [
  { id: 'home', to: '/', icon: 'lucide-house', label: () => __('Home'), routes: ['Home'] },
  { id: 'orders', to: '/orders', label: () => __('Orders'), routes: ['Orders', 'OrderDetail'] },
  { id: 'quotes', to: '/quotes', label: () => __('Quotes'), routes: ['Quotes', 'QuoteDetail'], visible: () => b2bEnabled.value },
  { id: 'customers', to: '/customers', label: () => __('Customers'), routes: ['Customers', 'CustomerDetail'] },
  { id: 'discounts', to: '/discounts', label: () => __('Discounts'), routes: ['Discounts', 'DiscountNew', 'DiscountDetail'] },
  { id: 'products', to: '/products', label: () => __('Products'), routes: ['Products', 'ProductDetail', 'Pricing'] },
  { id: 'stock', to: '/inventory', label: () => __('Stock'), routes: ['Inventory', 'Adjustments'] },
  {
    id: 'categories',
    to: '/categories',
    label: () => __('Categories'),
    routes: ['Categories'],
    // The ERP's category tree lives in neoffice_theme: elsewhere there is no such page.
    visible: () => bootValue('neoffice_theme', false),
  },
  { id: 'collections', to: '/collections', label: () => __('Collections'), routes: ['Collections', 'CollectionDetail'] },
  { id: 'reviews', to: '/reviews', label: () => __('Reviews'), routes: ['Reviews', 'ReviewDetail'] },
  // The menus are the site editor's, which draws its own full page: the tab leads there but no head is drawn over it.
  { id: 'menus', to: '/storefront/site/menus', label: () => __('Menus'), routes: [] },
  { id: 'settings', to: '/settings', label: () => __('Settings'), routes: ['Settings'] },
]

export function shopTabs() {
  return TABS.filter((tab) => !tab.visible || tab.visible()).map((tab) => ({ ...tab, label: tab.label() }))
}

// The tab a route belongs to, or null for a page that is not one of the shop's tabs (Options, Themes, Translations…).
export function shopTabOf(routeName) {
  return TABS.find((tab) => tab.routes.includes(routeName))?.id ?? null
}
