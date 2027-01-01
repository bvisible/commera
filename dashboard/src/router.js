import { createRouter, createWebHistory } from 'vue-router'
import { bootValue, canUseAutomations, isAdmin, questAutomations } from './data/boot' // //// Neoffice — bootValue: the Categories route; canUseAutomations: the automation engine
import { customPluginEntry, firstPageRoute, firstPluginRoute } from './ia/plugins'
import { ia } from './ia/store'
import { SETTINGS_TABS } from './ia/settings'
import { attachSettingsRouter, DEFAULT_SETTINGS_TAB, failArrival, SETTINGS_ROUTE_NAME } from './ia/settingsRoute'

//// Neoffice — upstream keeps here the reports of a site without Insights: ours are always these screens, see below.
const routes = [
  { path: '/', name: 'Home', component: () => import('./pages/Home.vue') },
  // The phone's list of every page without a tab.
  { path: '/menu', name: 'Menu', component: () => import('./pages/Menu.vue') },
  { path: '/orders', name: 'Orders', component: () => import('./pages/Orders.vue') },
  { path: '/orders/:id', name: 'OrderDetail', component: () => import('./pages/OrderDetail.vue'), meta: { split: true } },
  { path: '/quotes', name: 'Quotes', component: () => import('./pages/Quotes.vue') },
  { path: '/quotes/:id', name: 'QuoteDetail', component: () => import('./pages/QuoteDetail.vue'), meta: { split: true } },
  { path: '/products', name: 'Products', component: () => import('./pages/Products.vue') },
  // `split`: the page owns its own scroll — a form pane and a summary pane
  // side by side, the way Helpdesk's ticket screen does it.
  { path: '/products/:id', name: 'ProductDetail', component: () => import('./pages/ProductDetail.vue'), meta: { split: true } },
  { path: '/collections', name: 'Collections', component: () => import('./pages/Collections.vue') },
  {
    path: '/collections/:id',
    name: 'CollectionDetail',
    redirect: (to) => ({ path: '/collections', query: { collection: to.params.id } }),
  },
  // //// Neoffice — the ERP's category tree (pages/Categories.vue): neoffice_theme reads and writes it.
  {
    path: '/categories',
    name: 'Categories',
    component: () => import('./pages/Categories.vue'),
    beforeEnter: () => bootValue('neoffice_theme', false) || '/collections',
  },
  { path: '/attributes', name: 'Attributes', component: () => import('./pages/Attributes.vue') },
  { path: '/inventory', name: 'Inventory', component: () => import('./pages/Inventory.vue') },
  { path: '/inventory/adjustments', name: 'Adjustments', component: () => import('./pages/Adjustments.vue') },
  { path: '/pricing', name: 'Pricing', component: () => import('./pages/Pricing.vue') },
  { path: '/discounts', name: 'Discounts', component: () => import('./pages/Discounts.vue') },
  { path: '/discounts/new/:type', name: 'DiscountNew', component: () => import('./pages/DiscountDetail.vue'), meta: { split: true } },
  { path: '/discounts/:id', name: 'DiscountDetail', component: () => import('./pages/DiscountDetail.vue'), meta: { split: true } },
  // //// Neoffice — our list of ERPNext's gift cards, in the place of upstream's (pages/GiftCards.vue: its own engine is off).
  { path: '/gift-cards', name: 'GiftCards', component: () => import('./pages/NeoGiftCards.vue') },
  // //// Neoffice — a card opens in a drawer over our list: upstream's page of a card belongs to its own engine, which is not in service.
  { path: '/gift-cards/:id', name: 'GiftCardDetail', redirect: (to) => ({ path: '/gift-cards', query: { card: to.params.id } }) },
  // //// Neoffice — both automation routes lead home where Frappe has no automation engine (Frappe 15).
  { path: '/automations', name: 'Automations', component: () => import('./pages/Automations.vue'), beforeEnter: () => canUseAutomations || '/' },
  // Single route record covers `/automations/new` and `/automations/:id` so useUnsavedGuard survives first save.
  {
    path: '/automations/:id',
    name: 'AutomationEditor',
    component: () => import('./pages/AutomationEditor.vue'),
    meta: { fullscreen: true },
    //// Neoffice — on Frappe 15 the editor is Quest's: leave the dashboard for it, whether the automation is new or not.
    beforeEnter: (to) => {
      if (!canUseAutomations) return '/'
      if (!questAutomations) return true
      window.location.assign(`/automations/app/workflows/${to.params.id}`)
      return false
    },
  },
  { path: '/customers', name: 'Customers', component: () => import('./pages/Customers.vue') },
  { path: '/customers/:id', name: 'CustomerDetail', component: () => import('./pages/CustomerDetail.vue'), meta: { split: true } },
  { path: '/reviews', name: 'Reviews', component: () => import('./pages/Reviews.vue') },
  { path: '/reviews/:id', name: 'ReviewDetail', component: () => import('./pages/ReviewDetail.vue') },
  // //// Neoffice — the questions visitors ask about the products; an open one is in the address (`?question=`).
  { path: '/questions', name: 'Questions', component: () => import('./pages/Questions.vue') },
  // Overview is the dashboard, so /analytics itself holds nothing: it opens
  // the first report.
  //// Neoffice — upstream shows Insights dashboards at these addresses: the reports stay this dashboard's own screens.
  { path: '/analytics', redirect: '/analytics/revenue' },
  { path: '/analytics/sales', redirect: '/analytics/revenue' },
  { path: '/analytics/revenue', name: 'RevenueReport', component: () => import('./pages/analytics/Revenue.vue') },
  { path: '/analytics/inventory', name: 'InventoryReport', component: () => import('./pages/analytics/Inventory.vue') },
  { path: '/analytics/storefront', name: 'StorefrontReport', component: () => import('./pages/analytics/Storefront.vue') },
  { path: '/storefront/theme', name: 'StorefrontTheme', component: () => import('./pages/storefront/Themes.vue') },
  {
    path: '/storefront/theme/store/:name',
    name: 'StorefrontStoreTheme',
    component: () => import('./pages/storefront/StoreThemeDetail.vue'),
    props: true,
  },
  {
    path: '/storefront/theme/:theme/editor',
    name: 'StorefrontThemeEditor',
    component: () => import('./pages/storefront/ThemeEditorRoute.vue'),
    meta: { fullscreen: true },
  },
  // //// Neoffice — the shop's menus are the site's: its own menu screens (pages/storefront/Navigation*.vue, kept
  // //// as upstream wrote them) are left for the site editor, the one Builder opens too.
  { path: '/storefront/navigation', redirect: '/storefront/site/menus' },
  { path: '/storefront/navigation/:menu', redirect: '/storefront/site/menus' },
  { path: '/storefront/menus', redirect: '/storefront/site/menus' },
  { path: '/storefront/menus/:menu', redirect: '/storefront/site/menus' },
  { path: '/storefront/translations', name: 'StorefrontTranslations', component: () => import('./pages/storefront/Translations.vue') },
  {
    path: '/storefront/translations/:lang/:resource',
    name: 'StorefrontTranslationEditor',
    component: () => import('./pages/storefront/TranslationEditor.vue'),
    // The editor's two panes scroll on their own, under a header that stays put.
    meta: { split: true },
  },
  // //// Neoffice — the shop's information pages are the site's own pages, written in the site editor: its own page
  // //// screens (the Pages and PageDetail views, kept as upstream wrote them) are left for the editor.
  { path: '/storefront/pages', redirect: '/storefront/site/pages' },
  { path: '/storefront/pages/new', redirect: '/storefront/site/pages' },
  { path: '/storefront/pages/:name', redirect: '/storefront/site/pages' },
  // //// Neoffice — the site editor (menus, footer, appearance, information pages) is the Builder's bundle,
  // //// mounted here as Builder mounts it: one editor and one data, with or without a shop.
  { path: '/storefront/site/:path(.*)*', name: 'StorefrontSiteEditor', component: () => import('./pages/storefront/SiteEditor.vue') },
  // No component on purpose: RouterView renders nothing for a matched record without one,
  // so the page App.vue hands it stays mounted behind the modal.
  {
    // No tab is the phone's list of sections; on a desktop it shows the default tab.
    path: '/settings/:tab?',
    name: SETTINGS_ROUTE_NAME,
    // beforeEnter, not `redirect`: a redirect function must always return a location,
    // and an unknown tab is the only case that moves.
    beforeEnter: (to) => {
      if (!SETTINGS_TABS.length) return '/' // //// Neoffice — no part is offered to who runs no part of the store (neoSettingsTabs.js)
      if (!to.params.tab) return true
      const known = SETTINGS_TABS.some((settingsTab) => settingsTab.value === to.params.tab)
      return known ? true : { path: `/settings/${DEFAULT_SETTINGS_TAB}`, replace: true }
    },
  },
  // Before /plugins/:app, which would take `custom` for an app.
  { path: '/plugins/custom/:plugin', redirect: (to) => customPluginEntry(to.params.plugin) },
  {
    path: '/plugins/custom/:plugin/:path(.*)*',
    name: 'CustomPluginPage',
    component: () => import('./pages/CustomPluginPage.vue'),
  },
  // Like /analytics, an app with several pages is a disclosure in the sidebar, so its own path opens the first page.
  {
    path: '/plugins/:app',
    redirect: (to) =>
      firstPageRoute(to.params.app) ?? { name: 'NotFound', params: { pathMatch: to.path.slice(1).split('/') } },
  },
  { path: '/plugins/:app/:page/:path(.*)*', name: 'PluginPage', component: () => import('./pages/PluginPage.vue') },
  { path: '/no-pages', name: 'NoPages', component: () => import('./pages/NoPages.vue') },
  // Last, so it only catches what nothing above claimed: without it an unknown path rendered the
  // shell with an empty content area, which reads as a screen that failed to load.
  { path: '/:pathMatch(.*)*', name: 'NotFound', component: () => import('./pages/NotFound.vue') },
]

export const router = createRouter({
  history: createWebHistory('/commera'),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

// ia/settingsRoute derives the dialog's open/tab state from the URL, and needs the
// instance to push and to remember the page the dialog was opened over.
attachSettingsRouter(router)

// The installed app always launches at its manifest start_url, so resume the page that was open last.
router.beforeEach((to) => {
  if (to.query.source !== 'installed-app') return true
  const lastPage = ia.lastPage ? router.resolve(ia.lastPage) : null
  if (!lastPage || lastPage.name === 'NotFound') return { path: '/', replace: true }
  return { path: lastPage.path, query: lastPage.query, hash: lastPage.hash, replace: true }
})

router.beforeEach((to) => {
  if (isAdmin || to.name === 'Menu' || to.name === SETTINGS_ROUTE_NAME || to.path.startsWith('/plugins/')) return true
  const target = firstPluginRoute() ?? '/no-pages'
  return to.path === target ? true : { path: target, replace: true }
})

// A rebuild renames every lazy chunk, so a tab opened before it fails to import the next screen it has not loaded yet.
// A full load fetches the new chunk names; the remembered target stops a chunk that is really gone from reloading forever.
const STALE_CHUNK = /dynamically imported module|Importing a module script failed|Unable to preload CSS/
const STALE_CHUNK_RELOAD = 'commera:stale-chunk-reload'

router.onError((error, to) => {
  if (STALE_CHUNK.test(error?.message) && sessionStorage.getItem(STALE_CHUNK_RELOAD) !== to.fullPath) {
    sessionStorage.setItem(STALE_CHUNK_RELOAD, to.fullPath)
    window.location.assign(router.resolve(to.fullPath).href)
    return
  }
  failArrival()
})

router.afterEach((to, _from, failure) => {
  if (failure) return
  sessionStorage.removeItem(STALE_CHUNK_RELOAD)
  ia.lastPage = to.fullPath
})
