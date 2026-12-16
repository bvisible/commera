<!-- //// Neoffice — added file (no upstream equivalent): one level of the Categories page's tree, and what sits under it. -->
<script setup>
import { Badge, Button, Dropdown, Switch } from 'frappe-ui'
import { dropZone } from '../data/categoryTree'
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
  // { moved, over, zone } while a category is dragged, else null.
  drag: { type: Object, default: null },
  level: { type: Number, default: 0 },
})
const emit = defineEmits(['toggle', 'show', 'lift', 'over', 'drop', 'settle', 'key'])

const ARROWS = { ArrowUp: 'up', ArrowDown: 'down', ArrowRight: 'in', ArrowLeft: 'out' }

function itemsSaid(count) {
  // The context keeps these the shop's words: other apps translate the bare ones their own way.
  if (!count) return __('No item', null, 'Shop category')
  if (count === 1) return __('1 item', null, 'Shop category')
  return __('{0} items', [count], 'Shop category')
}

function lift(event, name) {
  event.dataTransfer.effectAllowed = 'move'
  // Firefox starts no drag without data.
  event.dataTransfer.setData('text/plain', name)
  event.dataTransfer.setDragImage(event.target.closest('[data-row]'), 24, 20)
  emit('lift', name)
}

function zoneOf(event) {
  const row = event.currentTarget.getBoundingClientRect()
  return dropZone((event.clientY - row.top) / Math.max(row.height, 1))
}

function arrow(event, name) {
  let direction = ARROWS[event.key]
  if (!event.altKey || !direction) return
  event.preventDefault()
  // Right goes deeper where the text runs from the left; the other way round where it does not.
  if (getComputedStyle(event.target).direction === 'rtl') {
    direction = { in: 'out', out: 'in' }[direction] ?? direction
  }
  emit('key', name, direction)
}
</script>

<template>
  <ul :role="level ? 'group' : 'tree'">
    <template v-for="name in names" :key="name">
      <li
        v-if="!kept || kept.has(name)"
        role="treeitem"
        :aria-expanded="tree.children.get(name).length ? !folded.has(name) : undefined"
        class="relative"
        :class="level ? 'ps-1 sm:ps-3' : ''"
      >
        <!-- the elbow from the guide line of the category above -->
        <span
          v-if="level"
          class="pointer-events-none absolute start-0 top-6 w-1 border-t border-outline-gray-2 sm:w-3"
          aria-hidden="true"
        />
        <div
          data-row
          class="relative flex min-h-12 items-center gap-2 rounded px-1 hover:bg-surface-gray-1"
          :class="drag?.over === name && drag.zone === 'inside' ? 'bg-surface-gray-3' : ''"
          @dragover="drag && (($event.preventDefault(), emit('over', name, zoneOf($event))))"
          @drop.prevent="emit('drop', name, zoneOf($event))"
        >
          <span
            v-if="drag?.over === name && drag.zone !== 'inside'"
            class="pointer-events-none absolute inset-x-0 h-0.5 bg-surface-gray-7"
            :class="drag.zone === 'before' ? 'top-0' : 'bottom-0'"
            aria-hidden="true"
          />
          <Button
            v-if="tree.children.get(name).length"
            variant="ghost"
            size="sm"
            :icon="folded.has(name) && !kept ? 'lucide-chevron-right' : 'lucide-chevron-down'"
            :aria-label="folded.has(name) ? __('Open the branch') : __('Fold the branch')"
            @click="emit('toggle', name)"
          />
          <span v-else class="size-7 shrink-0" />

          <!-- A span, not a button: Firefox drags no button. A phone moves through the menu; no drag under a search. -->
          <span
            v-if="rights.write && !kept"
            role="button"
            tabindex="0"
            :draggable="!busy"
            :data-grip="name"
            class="hidden h-7 w-5 shrink-0 cursor-grab items-center justify-center rounded text-ink-gray-4 hover:text-ink-gray-7 sm:flex"
            :aria-label="__('Move {0}', [tree.byName.get(name).title], 'Shop category')"
            :title="__('Drag to move')"
            @dragstart="lift($event, name)"
            @dragend="emit('settle')"
            @keydown="arrow($event, name)"
          >
            <span class="lucide-grip-vertical size-4" aria-hidden="true" />
          </span>

          <span
            class="flex size-8 shrink-0 items-center justify-center overflow-hidden rounded bg-surface-gray-2 text-ink-gray-6"
            :class="tree.byName.get(name).shown || tree.byName.get(name).holder ? '' : 'opacity-50'"
            aria-hidden="true"
          >
            <img
              v-if="tree.byName.get(name).image"
              :src="tree.byName.get(name).image"
              alt=""
              class="size-full object-cover"
            />
            <span
              v-else
              class="size-4"
              :class="
                tree.children.get(name).length
                  ? folded.has(name) && !kept
                    ? 'lucide-folder'
                    : 'lucide-folder-open'
                  : 'lucide-tag'
              "
            />
          </span>

          <!-- min-w-0: the title truncates instead of pushing the switch out of the row -->
          <div class="min-w-0 flex-1">
            <p
              class="truncate text-start text-base"
              :class="[
                tree.children.get(name).length ? 'font-medium' : '',
                tree.byName.get(name).shown || tree.byName.get(name).holder ? 'text-ink-gray-8' : 'text-ink-gray-5',
              ]"
              dir="auto"
              :title="tree.byName.get(name).title"
            >
              {{ tree.byName.get(name).title }}
            </p>
            <p class="text-sm text-ink-gray-5">
              <template v-if="tree.byName.get(name).holder">{{ __('Only holds categories') }} · </template>
              {{ itemsSaid(tree.byName.get(name).items) }}
              <span v-if="tree.byName.get(name).shown && !tree.byName.get(name).reachable" class="sm:hidden">
                · {{ __('Out of reach', null, 'Shop category') }}
              </span>
            </p>
          </div>

          <Badge
            v-if="tree.byName.get(name).shown && !tree.byName.get(name).reachable"
            theme="orange"
            class="hidden sm:inline-flex"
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
          class="ms-3 border-s border-outline-gray-2 sm:ms-4"
          :names="tree.children.get(name)"
          :tree="tree"
          :kept="kept"
          :folded="folded"
          :rights="rights"
          :busy="busy"
          :menu="menu"
          :drag="drag"
          :level="level + 1"
          @toggle="(child) => emit('toggle', child)"
          @show="(child) => emit('show', child)"
          @lift="(child) => emit('lift', child)"
          @over="(child, zone) => emit('over', child, zone)"
          @drop="(child, zone) => emit('drop', child, zone)"
          @settle="emit('settle')"
          @key="(child, direction) => emit('key', child, direction)"
        />
      </li>
    </template>
  </ul>
</template>
