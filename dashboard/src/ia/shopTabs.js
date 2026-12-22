//// Neoffice — added file (no upstream equivalent).
// The tabs of the shop's head (design board 07c, readme §6.13): one name, « Boutique », and the screens of the shop as its
// tabs. A page that is a tab gets the head from AppPageHeader; a detail page (an order, a product) keeps its back arrow.
import { b2bEnabled, bootValue } from '../data/boot'
import { __ } from '../data/translation'
import { activeNavTarget, sections } from './nav'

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
  { id: 'settings', to: '/settings', label: () => __('Settings', null, 'Shop tab'), routes: ['Settings'] },
]

export function shopTabs() {
  return TABS.filter((tab) => !tab.visible || tab.visible()).map((tab) => ({ ...tab, label: tab.label() }))
}

// Every destination of the navigation that has no tab of its own (reports, options, theme, translations, automations,
// quotes while B2B is off, a plugin's pages): the « More » tab. Read from the navigation, never restated, so a page added
// there is found here by itself.
export function moreItems() {
  const tabbed = new Set(shopTabs().map((tab) => tab.to))
  return sections
    .flatMap((section) => section.items)
    .flatMap((item) => item.children ?? [item])
    .filter((item) => item.to && !tabbed.has(item.to))
}

// The tab a page belongs to: its own, « more » for a page listed there, else null.
export function shopTabOf(routeName, path) {
  const own = TABS.find((tab) => tab.routes.includes(routeName) && (!tab.visible || tab.visible()))
  if (own) return own.id
  const target = path ? activeNavTarget(path) : null
  return target && moreItems().some((item) => item.to === target) ? 'more' : null
}
