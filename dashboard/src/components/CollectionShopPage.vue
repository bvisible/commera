<!-- //// Neoffice — added file (no upstream equivalent): a collection's slideshow and its place on the
     categories page, each shown only while the site has that part on. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Select, toast } from 'frappe-ui'
import { useAdminRead, useAdminAction, trySubmit } from '../data/api'
import { __ } from '../data/translation'

const props = defineProps({ collectionId: { type: String, required: true } })

const request = useAdminRead('collection_listing.get_settings', {
  params: () => ({ collection: props.collectionId }),
  refetch: true,
})
const saveAction = useAdminAction('collection_listing.save_settings')

const settings = ref({})
watch(
  () => request.data,
  (data) => {
    if (data) settings.value = data
  },
  { immediate: true },
)

const none = { label: __('None'), value: '' }
const slideshowOptions = computed(() => [
  none,
  ...(settings.value.slideshows ?? []).map((name) => ({ label: name, value: name })),
])
const groupOptions = [
  { label: __('Not listed'), value: '' },
  { label: __('Listed under Categories'), value: 'Category' },
  { label: __('Listed under Collections'), value: 'Collection' },
]

async function save(change) {
  settings.value = { ...settings.value, ...change }
  const params = { collection: props.collectionId, ...change }
  if (await trySubmit(saveAction, params)) toast.success(__('Saved'))
  else request.reload()
}
</script>

<template>
  <div v-if="'slideshow' in settings || 'listing_group' in settings" class="mb-3 grid gap-3 sm:grid-cols-2">
    <Select
      v-if="'slideshow' in settings"
      :model-value="settings.slideshow"
      :label="__('Slideshow')"
      :options="slideshowOptions"
      @update:model-value="(value) => save({ slideshow: value ?? '' })"
    />
    <Select
      v-if="'listing_group' in settings"
      :model-value="settings.listing_group"
      :label="__('On the categories page')"
      :options="groupOptions"
      @update:model-value="(value) => save({ listing_group: value ?? '' })"
    />
  </div>
</template>
