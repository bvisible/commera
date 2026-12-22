<!-- //// Neoffice — added file (no upstream equivalent).
//// The Commera-side adapter of the cockpit (the shared Neoffice chrome). The shop is an entry of Neoffice's menu
//// (« Boutique », Jérémy 22.12.2026): the cockpit draws the spaces, lights that entry and unfolds the shop's tabs under it;
//// the shop's own sections are the tabs at the top of its pages (ShopHead). When the bundle cannot load, the boot fails or
//// the site has switched the cockpit off, it says so and AppShell draws upstream's sidebar again, so a chrome outage never
//// leaves the merchant without a menu. At the merge: kept whole. -->
<template>
	<NeoCockpitBridge
		:surface-app="surfaceApp"
		:navigate="navigate"
		:on-search="openSearch"
		search-kbd="⌘K"
		@failed="$emit('failed')"
	/>
</template>

<script setup>
import { watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMethodAction } from '../data/api'
import { isAdmin } from '../data/boot'
import { activeNavTarget, productName } from '../ia/nav'
import { installShopTabs, menuItems, SHOP_ENTRY } from '../ia/menuTabs'
import '../ia/menuTabs.css'
import { search } from '../ia/search'
import { moreItems, shopTabOf, shopTabs } from '../ia/shopTabs'
import NeoCockpitBridge from './NeoCockpitBridge.vue'

defineEmits(['failed'])

const route = useRoute()
const router = useRouter()

// How this app appears in the chrome: the entry of the menu that the theme's boot adds (shop_door.py), and the brand's own
// drawing of a shop, served by the theme (its COCKPIT_APP_ICONS["commera"]).
const surfaceApp = {
	name: SHOP_ENTRY,
	title: productName,
	logo: '/assets/neoffice_theme/icons/streamline/shop.svg',
}

// A page of the shop is pushed in this router; every other address (the desk, another application) is a full load.
function navigate(path) {
	if (!path) return
	if (path === '/commera' || path.startsWith('/commera/')) router.push(path.slice('/commera'.length) || '/')
	else window.location.href = path
}

function openSearch() {
	search.open = true
}

const keepPlace = useMethodAction('neoffice_theme.workspace_tabs.set_tabs_place', { quiet: true })

// The key of the page in front among the menu's rows: its tab, or, for a page listed there without one, its address.
function activeKey() {
	const tab = shopTabOf(route.name, route.path)
	return tab === 'more' ? activeNavTarget(route.path) : tab
}

// Set up before the chrome mounts: it reads `window.neoffice_tabs` as it renders.
const shopMenu = installShopTabs(window, {
	items: () => menuItems(shopTabs(), moreItems(), { admin: isAdmin }),
	activeKey,
	go: (to) => router.push(to),
	save: (place) => keepPlace.submit({ place }),
})

watch(() => route.path, () => shopMenu.publish())
</script>
