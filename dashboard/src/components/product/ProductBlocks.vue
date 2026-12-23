<!-- //// Neoffice — added file (no upstream equivalent): the tabs under the description, or the notices of the page
     (design board 21), one line each, written in a small window. A change is part of the page's draft. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, FormControl } from 'frappe-ui'
import Draggable from 'vuedraggable'
import NeoQuestion from '../neo/NeoQuestion.vue'
import RichTextField from '../RichTextField.vue'
import ProductSection from './ProductSection.vue'
import RowHandle from './RowHandle.vue'
import { excerpt, rowKey } from '../../data/productSheet'
import { __ } from '../../data/translation'
import { useDraftWindow } from './draftWindow'

const props = defineProps({
  id: { type: String, required: true },
  title: { type: String, required: true },
  hint: { type: String, required: true },
  icon: { type: String, required: true },
  // The words of its window: { add, edit, name }.
  words: { type: Object, required: true },
  hasSubtitle: { type: Boolean, default: false },
})
const rows = defineModel({ type: Array, required: true })

const isOpen = ref(false)
const at = ref(-1)
const form = ref({ title: '', subtitle: '', content: '' })
const { opened, beforeClose } = useDraftWindow(form)
const isNew = computed(() => at.value < 0)

function edit(index = -1) {
  at.value = index
  form.value = { title: '', subtitle: '', content: '', ...(rows.value[index] ?? {}) }
  opened()
  isOpen.value = true
}
function keep() {
  const { title, subtitle, content } = form.value
  const row = { title: title.trim(), content, ...(props.hasSubtitle ? { subtitle: subtitle.trim() } : {}) }
  rows.value = isNew.value ? [...rows.value, row] : rows.value.map((each, index) => (index === at.value ? row : each))
  isOpen.value = false
}
function remove() {
  rows.value = rows.value.filter((_row, index) => index !== at.value)
  isOpen.value = false
}
const summary = (row) => row.subtitle || excerpt(row.content)
</script>

<template>
  <ProductSection :id="id" :title="title" :hint="hint">
    <template #actions>
      <Button icon-left="lucide-plus" :label="__('Add')" :aria-label="words.add" @click="edit()" />
    </template>
    <template v-if="rows.length" #default>
      <Draggable v-model="rows" :item-key="rowKey" handle="[data-drag-handle]" :animation="150" tag="ul" class="m-0 list-none p-0">
        <template #item="{ element, index }">
          <li class="neo-row">
            <RowHandle v-model="rows" :index="index" :label="element.title" />
            <span class="grid size-8 shrink-0 place-content-center rounded-4 bg-surface-gray-2 text-ink-gray-7" aria-hidden="true">
              <span class="size-4" :class="icon" />
            </span>
            <span class="min-w-0 flex-1">
              <span class="neo-line__name block break-words" dir="auto">{{ element.title }}</span>
              <span v-if="summary(element)" class="neo-line__meta block truncate" dir="auto">{{ summary(element) }}</span>
            </span>
            <Button variant="ghost" icon="lucide-pencil" :label="__('Edit {0}', [element.title])" @click="edit(index)" />
          </li>
        </template>
      </Draggable>
    </template>
  </ProductSection>
  <!-- Outside the card: beside its default slot, it was dropped as soon as there was a row. -->
  <NeoQuestion v-model:open="isOpen" :eyebrow="title" :title="isNew ? words.add : words.edit" :action="isNew ? __('Add') : __('Change')" :disabled="!form.title.trim()" :before-close="beforeClose" @submit="keep">
    <div class="space-y-4">
      <FormControl v-model="form.title" :label="__('Title')" :placeholder="words.name" required />
      <FormControl v-if="hasSubtitle" v-model="form.subtitle" :label="__('Line under the title')" />
      <RichTextField v-model="form.content" :label="__('Text')" min-height="min-h-32" />
    </div>
    <template #foot>
      <button v-if="!isNew" type="button" class="neo-textlink !text-ink-red-7" @click="remove">{{ __('Delete') }}</button>
    </template>
  </NeoQuestion>
</template>
