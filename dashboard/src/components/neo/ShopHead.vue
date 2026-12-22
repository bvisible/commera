<!-- //// Neoffice — added file (no upstream equivalent).
     The head of every tab of the shop (design board 07c, readme §6.13): the shop's name in Forum, its tabs, and under them the
     tab's own row (the chips of Settings, a list's filters). The page's own actions sit at the right of the name. -->
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Dropdown } from 'frappe-ui'
import { activeNavTarget } from '../../ia/nav'
import { moreItems, shopTabOf, shopTabs } from '../../ia/shopTabs'

const route = useRoute()
const tabs = computed(() => shopTabs())
const active = computed(() => shopTabOf(route.name, route.path))

// The pages without a tab of their own; the one in front names the « More » tab, so the head says where the merchant is.
const router = useRouter()
const more = computed(() => moreItems())
const moreOptions = computed(() => more.value.map((item) => ({ label: item.label, onClick: () => router.push(item.to) })))
const moreLabel = computed(() => {
  const target = active.value === 'more' ? activeNavTarget(route.path) : null
  return more.value.find((item) => item.to === target)?.label ?? __('More')
})

// Twelve tabs do not always fit beside the cockpit: the lit one scrolls into view, so the page in front is never off screen.
const nav = ref(null)
function showActive() {
  nextTick(() => nav.value?.querySelector('[aria-current="page"]')?.scrollIntoView({ inline: 'nearest', block: 'nearest', behavior: 'instant' }))
}
// The room for the tabs changes after they are drawn (the cockpit mounts beside the page, the font loads): the lit tab is
// brought back into view each time.
let observer = null
onMounted(() => {
  showActive()
  document.fonts?.ready.then(showActive)
  observer = typeof ResizeObserver === 'function' ? new ResizeObserver(showActive) : null
  if (nav.value) observer?.observe(nav.value)
})
onBeforeUnmount(() => observer?.disconnect())
watch(active, showActive)
</script>

<template>
  <div class="neo-head">
    <div class="neo-head__title">
      <!-- data-page-title: the hook style.css lifts the ancestor breadcrumbs to AA through. -->
      <h1 class="neo-head__name" data-page-title>{{ __('Shop') }}</h1>
      <div class="neo-head__actions">
        <slot name="actions" />
      </div>
    </div>
    <nav ref="nav" class="neo-tabs" :aria-label="__('Shop')">
      <template v-for="tab in tabs" :key="tab.id">
        <!-- « More » sits before Settings, which stays last as on the board. -->
        <Dropdown v-if="tab.id === 'settings' && moreOptions.length" :options="moreOptions">
          <button type="button" class="neo-tab gap-1" :aria-current="active === 'more' ? 'page' : undefined">
            {{ moreLabel }}
            <span class="lucide-chevron-down size-4" aria-hidden="true" />
          </button>
        </Dropdown>
        <RouterLink
          :to="tab.to"
          class="neo-tab"
          :class="{ 'neo-tab--home': tab.icon }"
          :aria-label="tab.icon ? tab.label : undefined"
          :aria-current="active === tab.id ? 'page' : undefined"
        >
          <span v-if="tab.icon" :class="[tab.icon, 'size-[18px]']" aria-hidden="true" />
          <template v-else>{{ tab.label }}</template>
        </RouterLink>
      </template>
    </nav>
    <div v-if="$slots.row" class="neo-head__row">
      <slot name="row" />
    </div>
  </div>
</template>
