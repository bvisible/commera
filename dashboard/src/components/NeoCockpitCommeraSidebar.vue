<!-- //// Neoffice — added file (no upstream equivalent).
//// The Commera-side adapter of the cockpit (the shared Neoffice chrome): it turns the dashboard's own navigation into the
//// menu the chrome draws and hands it to NeoCockpitBridge. When the bundle cannot load, the boot fails or the site has
//// switched the cockpit off, it says so and AppShell draws upstream's sidebar again, so a chrome outage never leaves the
//// merchant without a menu. At the merge: kept whole. -->
<template>
	<NeoCockpitBridge
		:surface-app="surfaceApp"
		:context-nav="contextNav"
		:navigate="navigate"
		:on-search="openSearch"
		search-kbd="⌘K"
		@failed="$emit('failed')"
	/>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { isAdmin } from '../data/boot'
import { __ } from '../data/translation'
import { activeNavTarget, productName, sections } from '../ia/nav'
import { cockpitSections } from '../ia/cockpitNav'
import { search } from '../ia/search'
import { openSettings } from '../ia/settings'
import NeoCockpitBridge from './NeoCockpitBridge.vue'

defineEmits(['failed'])

const route = useRoute()
const router = useRouter()

// How this app appears in the chrome's module switcher: the brand's own drawing of a shop, served by the theme (the
// theme's COCKPIT_APP_ICONS["commera"] names the same file for the tile of the apps screen).
const surfaceApp = {
	name: 'commera',
	title: productName,
	logo: '/assets/neoffice_theme/icons/streamline/shop.svg',
}

function navigate(path) {
	if (!path) return
	if (path.startsWith('/app') || path.startsWith('http')) window.location.href = path
	else router.push(path)
}

function openSearch() {
	search.open = true
}

// What the native sidebar kept in its header menu and the phone in its More sheet, for who runs the store.
const storeActions = computed(() =>
	isAdmin
		? [
				{
					label: __('Settings'),
					icon: 'lucide-settings',
					active: false,
					onClick: () => openSettings(),
				},
				{
					label: __('View storefront'),
					icon: 'lucide-external-link',
					active: false,
					onClick: () => window.open('/', '_blank', 'noopener'),
				},
			]
		: [],
)

const contextNav = computed(() => {
	// Reading route.path keeps the active row in step with navigation.
	const activeTarget = activeNavTarget(route.path)
	const menu = cockpitSections(sections, { activeTarget, go: navigate })
	return storeActions.value.length ? [...menu, { label: __('Store'), items: storeActions.value }] : menu
})
</script>
