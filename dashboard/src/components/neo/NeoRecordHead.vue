<!-- //// Neoffice — added file (no upstream equivalent).
     The head of a record's page (design boards 04 and 08): where it sits, its initial, its name and state, the figure that matters,
     then its tabs. A phone keeps upstream's row (back, name, actions) and draws the band under it, in the page. -->
<script setup>
import { nextTick, ref } from 'vue'
import { PageHeader, PageHeaderBackButton, Skeleton, Tooltip } from 'frappe-ui'
import { initialOf } from '../../data/format'
import { useIsMobile } from '../../utils/useIsMobile'

const props = defineProps({
  title: { type: String, default: '' },
  // [{ label, route }]: the pages above this one, the closest last.
  parents: { type: Array, required: true },
  // { label, tone, hint }: tone is one of .neo-pill's, hint the rule behind the state.
  state: { type: Object, default: null },
  meta: { type: String, default: '' },
  figure: { type: String, default: '' },
  figureLabel: { type: String, default: '' },
  // [{ id, label, alert }]: `alert` marks a tab that holds a field to fix.
  tabs: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
})
const tab = defineModel('tab', { type: String, default: '' })

const isMobile = useIsMobile()
const list = ref(null)

const KEYS = { ArrowRight: 1, ArrowLeft: -1 }
async function move(event) {
  const step = KEYS[event.key]
  if (!step) return
  event.preventDefault()
  const turned = getComputedStyle(list.value).direction === 'rtl' ? -step : step
  const at = props.tabs.findIndex((row) => row.id === tab.value)
  tab.value = props.tabs[(at + turned + props.tabs.length) % props.tabs.length].id
  await nextTick()
  requestAnimationFrame(() => list.value?.querySelector('[aria-selected="true"]')?.focus())
}
</script>

<template>
  <PageHeader v-if="isMobile">
    <div class="flex w-full items-center justify-between gap-2 py-2">
      <div class="flex min-w-24 flex-1 items-center gap-1">
        <PageHeaderBackButton class="-ms-2 shrink-0" :fallback-route="parents.at(-1).route" />
        <p class="m-0 min-w-0 truncate text-lg-semibold text-ink-gray-8" dir="auto">{{ title }}</p>
      </div>
      <div class="ms-auto flex shrink-0 items-center justify-end gap-2"><slot name="actions" /></div>
    </div>
  </PageHeader>
  <component :is="isMobile ? 'div' : PageHeader" class="neo-record-head" :class="{ '!border-b-0 !px-6': !isMobile }">
    <div class="w-full min-w-0">
      <div v-if="!isMobile" class="neo-record-head__top">
        <nav class="neo-crumbs" :aria-label="__('Breadcrumb')">
          <template v-for="parent in parents" :key="parent.label">
            <RouterLink :to="parent.route">{{ parent.label }}</RouterLink>
            <span aria-hidden="true">›</span>
          </template>
          <b class="truncate" dir="auto">{{ title }}</b>
        </nav>
        <div class="neo-head__actions"><slot name="actions" /></div>
      </div>

      <div class="neo-record-head__row">
        <span class="neo-record-head__initial" aria-hidden="true">{{ initialOf(title).toLocaleUpperCase() }}</span>
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-x-3.5 gap-y-1.5">
            <h1 class="neo-record-head__name" dir="auto" data-page-title>{{ title }}</h1>
            <Tooltip v-if="state?.hint" :text="state.hint">
              <span class="neo-pill" :class="`neo-pill--${state.tone}`" tabindex="0">{{ state.label }}</span>
            </Tooltip>
            <span v-else-if="state" class="neo-pill" :class="`neo-pill--${state.tone}`">{{ state.label }}</span>
          </div>
          <Skeleton v-if="loading" class="mt-1.5 h-4 w-48 rounded-4" />
          <p v-else-if="meta || $slots.meta" class="neo-record-head__meta"><slot name="meta">{{ meta }}</slot></p>
        </div>
        <div v-if="figure" class="neo-record-head__figure">
          <div class="neo-record-head__number">{{ figure }}</div>
          <div class="neo-eyebrow">{{ figureLabel }}</div>
        </div>
      </div>

      <div ref="list" class="neo-record-tabs" role="tablist" :aria-label="title" @keydown="move">
        <button
          v-for="row in tabs"
          :key="row.id"
          type="button"
          role="tab"
          class="neo-record-tab"
          :aria-selected="row.id === tab"
          :tabindex="row.id === tab ? 0 : -1"
          @click="tab = row.id"
        >
          {{ row.label }}
          <span v-if="row.alert" class="neo-record-tab__alert" role="img" :aria-label="__('A field to fix')" />
        </button>
      </div>
    </div>
  </component>
</template>
