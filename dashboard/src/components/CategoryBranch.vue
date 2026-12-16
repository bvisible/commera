<!-- //// Neoffice — added file (no upstream equivalent): one level of the Categories page's tree, and what sits under it. -->
<script setup>
import { Badge, Button, Dropdown, Switch } from 'frappe-ui'
import { __ } from '../data/translation'

defineOptions({ name: 'CategoryBranch' })

defineProps({
  names: { type: Array, required: true },
  tree: { type: Object, required: true },
  // Null when nothing is searched: every row shows, and the folded branches stay folded.
  kept: { type: Set, default: null },
  folded: { type: Set, required: true },
  // { write, create } of the reader, as the server answers them.
  rights: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  menu: { type: Function, required: true },
})
const emit = defineEmits(['toggle', 'show'])

function itemsSaid(count) {
  // The context keeps these the shop's words: other apps translate the bare ones their own way.
  if (!count) return __('No item', null, 'Shop category')
  if (count === 1) return __('1 item', null, 'Shop category')
  return __('{0} items', [count], 'Shop category')
}
</script>

<template>
  <ul>
    <template v-for="name in names" :key="name">
      <li v-if="!kept || kept.has(name)" class="py-0.5">
        <div class="flex min-h-10 items-center gap-2">
          <Button
            v-if="tree.children.get(name).length"
            variant="ghost"
            size="sm"
            :icon="folded.has(name) && !kept ? 'lucide-chevron-right' : 'lucide-chevron-down'"
            :aria-label="folded.has(name) ? __('Open the branch') : __('Fold the branch')"
            :aria-expanded="!folded.has(name)"
            @click="emit('toggle', name)"
          />
          <span v-else class="size-7 shrink-0" />

          <!-- min-w-0: the title truncates instead of pushing the switch out of the row -->
          <div class="min-w-0 flex-1">
            <p class="truncate text-start text-base text-ink-gray-8" dir="auto" :title="tree.byName.get(name).title">
              {{ tree.byName.get(name).title }}
            </p>
            <p class="text-sm text-ink-gray-5">
              <template v-if="tree.byName.get(name).holder">{{ __('Only holds categories') }} · </template>
              {{ itemsSaid(tree.byName.get(name).items) }}
            </p>
          </div>

          <Badge
            v-if="tree.byName.get(name).shown && !tree.byName.get(name).reachable"
            theme="orange"
            :label="__('Out of reach', null, 'Shop category')"
            :title="__('A category above it is hidden: visitors cannot reach it.')"
          />
          <Switch
            v-if="!tree.byName.get(name).holder"
            :model-value="tree.byName.get(name).shown"
            :disabled="!rights.write || busy"
            :aria-label="__('On the shop: {0}', [tree.byName.get(name).title])"
            @update:model-value="emit('show', tree.byName.get(name))"
          />
          <Dropdown :options="menu(tree.byName.get(name))">
            <Button
              icon="lucide-ellipsis"
              variant="ghost"
              :aria-label="__('More actions for {0}', [tree.byName.get(name).title])"
            />
          </Dropdown>
        </div>

        <CategoryBranch
          v-if="tree.children.get(name).length && (kept || !folded.has(name))"
          class="ms-3 border-s border-outline-gray-1 ps-3"
          :names="tree.children.get(name)"
          :tree="tree"
          :kept="kept"
          :folded="folded"
          :rights="rights"
          :busy="busy"
          :menu="menu"
          @toggle="(child) => emit('toggle', child)"
          @show="(child) => emit('show', child)"
        />
      </li>
    </template>
  </ul>
</template>
