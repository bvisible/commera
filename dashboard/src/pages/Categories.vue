<!-- //// Neoffice — added file (no upstream equivalent): the ERP's category tree in the Catalogue. -->
<script setup>
// The tree is the ERP's Item Groups, as neoffice_theme reads and writes it (shop_categories.py, the screen of the
// Website space): the same rules and the same rights. This page decides nothing and keeps no rule of its own.
import { computed, nextTick, ref } from 'vue'
import { Button, dialog, toast } from 'frappe-ui'
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import SearchInput from '../components/SearchInput.vue'
import CategoryBranch from '../components/CategoryBranch.vue'
import CategoryPageDrawer from '../components/neo/CategoryPageDrawer.vue'
import { useMethodAction, useMethodRead, trySubmit } from '../data/api'
import { dropTarget, indexTree, keyTarget, matching, moveTarget, parentOptions, within } from '../data/categoryTree'
import { __ } from '../data/translation'
import { useCreateQuery } from '../utils/useCreateQuery'

const API = 'neoffice_theme.shop_categories.'

const categoriesRequest = useMethodRead(API + 'get_categories')
const shownAction = useMethodAction(API + 'set_shown')
const addAction = useMethodAction(API + 'add')
const moveAction = useMethodAction(API + 'move')

const data = computed(() => categoriesRequest.data)
const tree = computed(() => indexTree(data.value?.nodes ?? []))
const rights = computed(() => data.value?.rights ?? {})
const busy = computed(() => shownAction.loading || addAction.loading || moveAction.loading)
const query = ref('')
const kept = computed(() => matching(tree.value, query.value))
// The tree comes open whole: the hierarchy is what the page is there to show.
const folded = ref(new Set())
const drag = ref(null)

function foldAll() {
  folded.value = new Set([...tree.value.byName.keys()].filter((name) => tree.value.children.get(name).length))
}

function lift(name) {
  drag.value = { moved: name, over: null, zone: null }
}

function dragOver(over, zone) {
  if (!drag.value || within(tree.value, over, drag.value.moved)) return
  if (drag.value.over !== over || drag.value.zone !== zone) drag.value = { ...drag.value, over, zone }
}

async function drop(over, zone) {
  const moved = drag.value?.moved
  drag.value = null
  if (moved) await move(dropTarget(tree.value, data.value.root, moved, over, zone))
}

async function arrow(name, direction) {
  if (busy.value) return
  if (!(await move(keyTarget(tree.value, data.value.root, name, direction)))) return
  await nextTick()
  document.querySelector(`[data-grip="${CSS.escape(name)}"]`)?.focus()
}

// What was moved stays in view: the category it went into is opened.
async function move(params) {
  if (!params || !(await write(moveAction, params))) return false
  if (folded.value.has(params.parent)) toggle(params.parent)
  return true
}

function toggle(name) {
  const next = new Set(folded.value)
  if (!next.delete(name)) next.add(name)
  folded.value = next
}

async function write(action, params) {
  if (!(await trySubmit(action, params))) return false
  await categoriesRequest.reload()
  return true
}

async function show(node) {
  if (!(await write(shownAction, { name: node.name, shown: node.shown ? 0 : 1 }))) return
  const also = shownAction.data?.also_shown ?? []
  if (also.length) toast.success(__('Also shown, to reach it: {0}', [also.join(', ')]))
}

function parentField(name, value) {
  return {
    name: 'parent',
    label: __('Under', null, 'Shop category'),
    type: 'select',
    options: parentOptions(tree.value, data.value.root, name, __('First level')),
    defaultValue: value,
    required: true,
  }
}

function addCategory(under) {
  if (!data.value?.available) return
  dialog.prompt({
    title: __('New category'),
    message: __('It is shown on the shop as soon as products are filed under it.'),
    fields: [{ name: 'title', label: __('Name'), required: true }, parentField(null, under ?? data.value.root)],
    confirmLabel: __('Add category'),
    onConfirm: async ({ values }) => {
      if (!(await write(addAction, { title: values.title, parent: values.parent, shown: 1 }))) return
      if (folded.value.has(values.parent)) toggle(values.parent)
      toast.success(__('"{0}" created', [values.title.trim()]))
    },
  })
}

function moveUnder(node) {
  dialog.prompt({
    title: __('Move "{0}"', [node.title]),
    message: __('Its address on the shop does not change.'),
    fields: [parentField(node.name, node.parent ?? data.value.root)],
    confirmLabel: __('Move', null, 'Shop category'),
    onConfirm: async ({ values }) => {
      await move({ name: node.name, parent: values.parent, before: null })
    },
  })
}

// The picture, the text and the Google texts of a category's page (commera.api.admin.category_page).
const described = ref({ name: '', title: '' })
const describing = ref(false)
function describe(node) {
  described.value = { name: node.name, title: node.title }
  describing.value = true
}

function menu(node) {
  const up = moveTarget(tree.value, data.value.root, node.name, -1)
  const down = moveTarget(tree.value, data.value.root, node.name, 1)
  const actions = []
  if (rights.value.write && !node.holder) {
    actions.push({ label: __('Picture and text'), icon: 'lucide-image', onClick: () => describe(node) })
  }
  if (rights.value.create) {
    actions.push({ label: __('Add subcategory'), icon: 'lucide-plus', onClick: () => addCategory(node.name) })
  }
  if (rights.value.write) {
    if (up) actions.push({ label: __('Move up'), icon: 'lucide-arrow-up', onClick: () => move(up) })
    if (down) actions.push({ label: __('Move down'), icon: 'lucide-arrow-down', onClick: () => move(down) })
    actions.push({ label: __('Move under…'), icon: 'lucide-folder-input', onClick: () => moveUnder(node) })
  }
  actions.push({ label: __('Open in the ERP'), icon: 'lucide-arrow-up-right', onClick: () => window.open(node.open, '_blank') })
  return actions
}

useCreateQuery(() => addCategory())
</script>

<template>
  <AppPageHeader :title="__('Categories')">
    <template #actions>
      <Button
        v-if="rights.create"
        :label="__('Add category')"
        icon-left="lucide-plus"
        variant="solid"
        theme="gray"
        @click="addCategory()"
      />
    </template>
  </AppPageHeader>

  <PageBody>
    <p class="max-w-2xl text-p-base text-ink-gray-6">
      {{ __('This is the category tree of your ERP: the shop’s category pages and menu follow it. A collection is a selection you make by hand.') }}
    </p>
    <div class="mt-3 flex flex-wrap items-center gap-2">
      <SearchInput v-model="query" class="w-full sm:w-56" :placeholder="__('Search categories')" />
      <template v-if="tree.roots.length && !kept">
        <Button :label="__('Expand all')" icon-left="lucide-chevrons-up-down" @click="folded = new Set()" />
        <Button :label="__('Collapse all')" icon-left="lucide-chevrons-down-up" @click="foldAll" />
      </template>
    </div>
    <p v-if="rights.write && tree.roots.length && !kept" class="mt-2 hidden text-sm text-ink-gray-5 sm:block">
      {{ __('Drag a category by its handle to move it, or use Alt and the arrow keys.') }}
    </p>

    <ListSkeleton v-if="categoriesRequest.loading && !data" :columns="3" class="mt-3" />
    <CategoryBranch
      v-else-if="tree.roots.length"
      class="mt-3 max-w-4xl rounded-lg border border-outline-gray-2 p-2"
      :drag="drag"
      @lift="lift"
      @over="dragOver"
      @drop="drop"
      @settle="drag = null"
      @key="arrow"
      :names="tree.roots"
      :tree="tree"
      :kept="kept"
      :folded="folded"
      :rights="rights"
      :busy="busy"
      :menu="menu"
      @toggle="toggle"
      @show="show"
    />
    <EmptyState
      v-else
      icon="lucide-folder-tree"
      :title="__('No categories yet')"
      :description="__('Add one to sort what you sell.')"
    />
    <p v-if="kept && !kept.size" class="mt-4 text-base text-ink-gray-5">{{ __('No categories match that search') }}</p>
    <p v-if="data?.more" class="mt-4 text-sm text-ink-gray-5">{{ __('Only the first {0} are shown.', [data.nodes.length]) }}</p>
  </PageBody>

  <CategoryPageDrawer v-model:open="describing" :category="described.name" :title="described.title" @saved="categoriesRequest.reload()" />
</template>
