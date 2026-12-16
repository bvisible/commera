<!-- //// Neoffice — added file (no upstream equivalent): the ERP's category tree in the Catalogue. -->
<script setup>
// The tree is the ERP's Item Groups, as neoffice_theme reads and writes it (shop_categories.py, the screen of the
// Website space): the same rules and the same rights. This page decides nothing and keeps no rule of its own.
import { computed, ref, watch } from 'vue'
import { Button, dialog, toast } from 'frappe-ui'
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import SearchInput from '../components/SearchInput.vue'
import CategoryBranch from '../components/CategoryBranch.vue'
import { useMethodAction, useMethodRead, trySubmit } from '../data/api'
import { indexTree, matching, moveTarget, parentOptions } from '../data/categoryTree'
import { __ } from '../data/translation'
import { useCreateQuery } from '../utils/useCreateQuery'

const API = 'neoffice_theme.shop_categories.'
// A tree comes open whole when it is this small; a larger one shows its first level.
const OPEN_WHOLE = 60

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
const folded = ref(new Set())

const unfolded = watch(data, (answer) => {
  if (!answer?.nodes) return
  if (answer.nodes.length > OPEN_WHOLE) folded.value = new Set(tree.value.byName.keys())
  unfolded()
})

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
      await write(moveAction, { name: node.name, parent: values.parent, before: null })
    },
  })
}

function menu(node) {
  const up = moveTarget(tree.value, data.value.root, node.name, -1)
  const down = moveTarget(tree.value, data.value.root, node.name, 1)
  const actions = []
  if (rights.value.create) {
    actions.push({ label: __('Add subcategory'), icon: 'lucide-plus', onClick: () => addCategory(node.name) })
  }
  if (rights.value.write) {
    if (up) actions.push({ label: __('Move up'), icon: 'lucide-arrow-up', onClick: () => write(moveAction, up) })
    if (down) actions.push({ label: __('Move down'), icon: 'lucide-arrow-down', onClick: () => write(moveAction, down) })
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
    <SearchInput v-model="query" class="mt-3 w-full sm:w-56" :placeholder="__('Search categories')" />

    <ListSkeleton v-if="categoriesRequest.loading && !data" :columns="3" class="mt-3" />
    <CategoryBranch
      v-else-if="tree.roots.length"
      class="mt-3"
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
</template>
