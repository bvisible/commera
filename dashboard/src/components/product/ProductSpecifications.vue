<!-- //// Neoffice — added file (no upstream equivalent).
     The specifications of the product (design board 21), in the order its page shows them. -->
<script setup>
import { computed, nextTick, ref } from 'vue'
import { Button, TextInput } from 'frappe-ui'
import Draggable from 'vuedraggable'
import ProductPicker from './ProductPicker.vue'
import ProductSection from './ProductSection.vue'
import RowHandle from './RowHandle.vue'
import { useAdminAction } from '../../data/api'
import { rowKey, withCopiedSpecifications } from '../../data/productSheet'
import { __ } from '../../data/translation'

const props = defineProps({
  draft: { type: Object, required: true },
  item: { type: String, required: true },
})

const rows = computed({
  get: () => props.draft.specifications,
  set: (value) => (props.draft.specifications = value),
})

const list = ref(null)
async function add() {
  rows.value = [...rows.value, { label: '', value: '' }]
  await nextTick()
  const names = list.value?.querySelectorAll('input[data-spec-name], [data-spec-name] input')
  names?.[names.length - 1]?.focus()
}
const remove = (index) => (rows.value = rows.value.filter((_row, at) => at !== index))

const isCopying = ref(false)
const copyAction = useAdminAction('product_sheet.get_product_specifications')
async function copy([product]) {
  try {
    const copied = await copyAction.submit({ item_template: product.product })
    rows.value = withCopiedSpecifications(rows.value, copied)
    isCopying.value = false
  } catch {
    // The refusal is said in a toast; the window stays open.
  }
}
</script>

<template>
  <ProductSection id="product-specifications" :title="__('Specifications', null, 'Product page')" :hint="__('Shown on the product page, in this order.')">
    <template #actions>
      <button type="button" class="neo-textlink" @click="isCopying = true">{{ __('Copy from another product') }}</button>
    </template>
    <div ref="list">
      <Draggable v-model="rows" :item-key="rowKey" handle="[data-drag-handle]" :animation="150" tag="ul" class="m-0 list-none space-y-4 p-0 sm:space-y-2">
        <template #item="{ element, index }">
          <li class="flex items-start gap-2">
            <RowHandle v-model="rows" class="mt-[5px]" :index="index" :label="element.label" />
            <div class="grid min-w-0 flex-1 gap-1 sm:gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
              <TextInput v-model="element.label" data-spec-name :aria-label="__('Name of the specification')" :placeholder="__('Material')" />
              <TextInput v-model="element.value" :aria-label="element.label || __('Value')" :placeholder="__('Solid oak')" />
            </div>
            <Button class="mt-[5px]" variant="ghost" icon="lucide-x" :label="__('Remove {0}', [element.label || __('this line')])" @click="remove(index)" />
          </li>
        </template>
      </Draggable>
      <Button class="mt-2 -ms-1" variant="ghost" icon-left="lucide-plus" :label="__('Add a line')" @click="add" />
    </div>
    <ProductPicker
      v-model:open="isCopying"
      :eyebrow="__('Specifications', null, 'Product page')"
      :title="__('Copy from which product?')"
      :action="__('Copy', null, 'Specifications of another product')"
      :note="__('What is filled in here stays as it is.')"
      :left-out="item"
      with-specifications
      :loading="copyAction.loading"
      @pick="copy"
    />
  </ProductSection>
</template>
