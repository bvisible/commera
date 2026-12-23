<script setup>
import { computed, nextTick, ref } from 'vue' // //// Neoffice — nextTick, ref
import { Switch } from 'frappe-ui' // //// Neoffice
import CategoryPicker from '../CategoryPicker.vue'
import TagMultiSelect from '../TagMultiSelect.vue'
import ProductSection from './ProductSection.vue'
import { useCollections } from '../../data/collections'
import { __ } from '../../data/translation'

const props = defineProps({
  draft: { type: Object, required: true },
  layout: { type: String, default: 'stacked' },
})

const { collectionOptions, load: loadCollections } = useCollections()
loadCollections()

// A product filed under a group the picker does not offer still shows it, rather than looking uncollected.
const options = computed(() => {
  const offered = new Set(collectionOptions.value.map((option) => option.value))
  const missing = props.draft.collections.filter((name) => !offered.has(name))
  return [...collectionOptions.value, ...missing.map((name) => ({ label: name, value: name }))]
})

//// Neoffice — the collections read as chips, « Change » opens the picker (design board 04).
const isEditing = ref(false)
const picker = ref(null)
const chosen = computed(() => options.value.filter((option) => props.draft.collections.includes(option.value)))
async function edit() {
  isEditing.value = !isEditing.value
  await nextTick()
  if (isEditing.value) picker.value?.querySelector('button')?.focus()
}
</script>

<template>
  <!-- //// Neoffice — two cards instead of one, the collections as chips until they are changed. -->
  <template v-if="layout === 'stacked'">
    <ProductSection id="product-collections" :title="__('Collections')">
      <template #actions>
        <button type="button" class="neo-textlink" :aria-expanded="isEditing" @click="edit">
          {{ isEditing ? __('Close') : __('Change') }}
        </button>
      </template>
      <div v-if="isEditing" ref="picker">
        <TagMultiSelect
          v-model="draft.collections"
          class="w-full"
          :placeholder="__('Add a collection')"
          :options="options"
        />
      </div>
      <div v-else-if="draft.collections.length" class="flex flex-wrap gap-2">
        <span v-for="option in chosen" :key="option.value" class="neo-tag neo-tag--sand max-w-full">
          <span class="truncate">{{ option.label }}</span>
        </span>
      </div>
      <p v-else class="neo-help m-0">{{ __('In no collection yet.') }}</p>
      <!-- //// Neoffice — design board 21: ahead in the lists -->
      <div v-if="'featured' in draft" class="neo-row mt-3 !pb-0">
        <span class="min-w-0 flex-1">
          <span id="product-featured" class="neo-line__name block">{{ __('Ahead in the lists') }}</span>
          <span class="neo-help block">{{ __('Comes before the others.') }}</span>
        </span>
        <Switch v-model="draft.featured" aria-labelledby="product-featured" />
      </div>
    </ProductSection>
    <ProductSection :title="__('Category')">
      <CategoryPicker v-model="draft.category" :aria-label="__('Category')" />
    </ProductSection>
  </template>
  <!-- //// -->

  <section v-else class="space-y-4 border-b border-outline-gray-1 px-4 py-4">
    <TagMultiSelect
      v-model="draft.collections"
      class="w-full"
      :label="__('Collections')"
      :placeholder="__('Add a collection')"
      :options="options"
    />
    <CategoryPicker
      v-model="draft.category"
      :label="__('Category')"
    />
  </section>
</template>
