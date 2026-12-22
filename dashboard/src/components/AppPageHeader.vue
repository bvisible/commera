<script setup>
import { computed } from 'vue' //// Neoffice
import { useRoute } from 'vue-router'
import { Breadcrumbs, PageHeader, PageHeaderBackButton } from 'frappe-ui'
import ShopHead from './neo/ShopHead.vue' //// Neoffice
import { shopTabOf } from '../ia/shopTabs' //// Neoffice
import { useIsMobile } from '../utils/useIsMobile' //// Neoffice

const props = defineProps({
  title: { type: String, required: true },
  backTo: { type: [String, Object], default: null },
  breadcrumbs: { type: Array, default: null },
})

//// Neoffice — a page that is a tab of the shop (orders, products, settings…) wears the shop's head: its name, its tabs, then the
//// tab's own row (slot `row`). A detail page, with its back arrow, and a phone, with its bottom bar, keep upstream's single row.
const route = useRoute()
const isMobile = useIsMobile()
// A page listed under « More » (a report) wears it too, breadcrumbs or not: the tab itself names it, and the head is its way back.
const wearsShopHead = computed(() => {
  if (props.backTo || isMobile.value) return false
  const tab = shopTabOf(route.name, route.path)
  return tab === 'more' || (tab !== null && !props.breadcrumbs)
})
</script>

<template>
  <!-- //// Neoffice — the shop's head replaces upstream's row on a tab page. -->
  <PageHeader v-if="wearsShopHead" class="!border-b-0 !px-6">
    <ShopHead class="w-full">
      <template #actions><slot name="actions" /></template>
      <template v-if="$slots.row" #row><slot name="row" /></template>
    </ShopHead>
  </PageHeader>
  <PageHeader v-else>
    <div class="flex w-full items-center justify-between gap-2 py-2 sm:py-0">
      <!-- data-page-title: the hook style.css lifts the ancestor breadcrumbs to AA through. -->
      <!-- PageHeader's own row is `flex items-center justify-between` with nothing
           allowed to shrink, so without min-w-0 the title reports its full width and
           the page overflows sideways instead of the title ellipsising. -->
      <div class="flex min-w-24 flex-1 items-center gap-1 [&_.truncate]:[unicode-bidi:plaintext]" data-page-title>
        <!-- Desktop keeps its sidebar and its breadcrumbs; the phone has neither
             once the rail is gone, so `backTo` only becomes a control down there.
             It goes back through history and falls back to `backTo` on a cold load. -->
        <!-- `-ms-2` is optical alignment, not a nudge: the button is icon-only at
             its `size="md"` default, so it draws a 32px box around an 18px glyph
             and carries a 7px inset of its own. Pulling 8px back off PageHeader's
             12px `px-3` gutter puts the glyph at 11px, level with the content
             below, instead of the box's padding pushing it in to 19px. Recheck it
             if that button ever stops defaulting to `md`. -->
        <PageHeaderBackButton v-if="backTo" class="-ms-2 shrink-0 sm:hidden" :fallback-route="backTo" />
        <!-- `title` slot: a heading with controls in it, which neither a string nor breadcrumbs can carry. -->
        <slot name="title">
          <Breadcrumbs v-if="breadcrumbs" class="min-w-0" :items="breadcrumbs" />
          <h1 v-else class="min-w-0 truncate text-lg-semibold text-ink-gray-8" :title="title">{{ title }}</h1>
        </slot>
      </div>
      <div class="ms-auto flex shrink-0 items-center justify-end gap-2">
        <slot name="actions" />
      </div>
    </div>
  </PageHeader>
</template>

