<!-- //// Neoffice — added file (no upstream equivalent).
     One photo of a product (design board 22). The point is the page's own: it is asked on the cover, the one the shop crops. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, FormControl, toast, useFileUpload } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import { trySubmit, useAdminAction } from '../../data/api'
import { fileSize } from '../../data/importMapping'
import { focusPoints, focusPosition } from '../../data/productMedia'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const props = defineProps({
  // The page (a colour) the photo is on, its photos and the point it keeps: see commera.catalog.product_media.
  page: { type: String, required: true },
  title: { type: String, required: true },
  media: { type: Object, required: true },
  image: { type: String, default: '' },
})
const emit = defineEmits(['saved', 'remove'])
const open = defineModel('open', { type: Boolean, required: true })

const POINTS = focusPoints()
const at = computed(() => props.media.photos.findIndex((photo) => photo.image === props.image))
const photo = computed(() => props.media.photos[at.value] ?? null)
const isCover = computed(() => at.value === 0)

const blank = () => ({ description: photo.value?.description ?? '', focus: props.media.focus, replacedBy: '' })
const form = ref(blank())
const isDirty = computed(() => JSON.stringify(form.value) !== JSON.stringify(blank()))
const shown = computed(() => form.value.replacedBy || props.image)
const position = computed(() => (isCover.value ? focusPosition(form.value.focus) : 'center center'))

const size = ref('')
const weight = ref('')
const readSize = ({ target }) => (size.value = `${target.naturalWidth} × ${target.naturalHeight}`)

// What the shop sends for this photo to a phone, as it sends it.
async function readWeight() {
  weight.value = ''
  const address = photo.value?.phone
  if (!address || form.value.replacedBy) return
  try {
    const answer = await fetch(address)
    if (answer.ok && address === photo.value?.phone) weight.value = fileSize((await answer.blob()).size)
  } catch {
    // Told as « — »: it is a figure to know, nothing depends on it.
  }
}

watch(open, (isOpen) => {
  if (!isOpen) return
  form.value = blank()
  size.value = ''
  readWeight()
})

const facts = computed(() => [
  [__('Place', null, 'Rank of a photo'), __('{0} of {1}', [at.value + 1, props.media.photos.length])],
  [__('Role', null, 'What a photo is for'), isCover.value ? __('Cover', null, 'The first photo of a product') : __('Gallery')],
  [__('File'), size.value || '—'],
  [__('Sent to a phone'), weight.value || '—'],
])

const { upload, isUploading } = useFileUpload()
const picker = ref(null)
async function replace(event) {
  const [file] = event.target.files ?? []
  event.target.value = ''
  if (!file) return
  try {
    form.value.replacedBy = (await upload(file, { private: false })).file_url
    weight.value = ''
  } catch {
    toast.error(__('Could not upload {0}', [file.name]))
  }
}

const saveAction = useAdminAction('product_sheet.save_product_photo')
async function save() {
  if (saveAction.loading || isUploading.value) return
  if (!isDirty.value) return (open.value = false)
  const { description, focus, replacedBy } = form.value
  const saved = await trySubmit(saveAction, {
    style_attribute_variant: props.page,
    file_url: props.image,
    description,
    ...(isCover.value ? { focus } : {}),
    ...(replacedBy ? { replaced_by: replacedBy } : {}),
  })
  if (!saved) return
  open.value = false
  toast.success(__('Saved'))
  emit('saved')
}

async function beforeClose() {
  if (!isDirty.value) return true
  return askConfirm({
    title: __('Discard unsaved changes?'),
    message: __('The changes to this photo have not been saved.'),
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
}
function remove() {
  open.value = false
  emit('remove', { image: props.image, index: at.value })
}
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="title" :title="isCover ? __('Cover photo') : __('Photo {0}', [at + 1])" :before-close="beforeClose">
    <form id="product-photo" class="neo-photo" novalidate @submit.prevent="save">
      <div class="min-w-0">
        <div class="neo-photo__frame">
          <img :src="shown" :alt="form.description" @load="readSize" />
          <div v-if="isCover" class="neo-photo__points" role="radiogroup" :aria-label="__('The point to keep')">
            <label v-for="point in POINTS" :key="point.value" class="neo-photo__point" :style="{ left: point.x, top: point.y }">
              <input v-model="form.focus" type="radio" name="focus" class="sr-only" :value="point.value" :aria-label="point.label" />
              <span aria-hidden="true" />
            </label>
          </div>
        </div>
        <p v-if="isCover" class="neo-help mt-2">{{ __('Touch the point to keep when the photo is cropped.') }}</p>
      </div>
      <div class="min-w-0">
        <template v-if="isCover">
          <p class="neo-eyebrow mb-3">{{ __('What it gives') }}</p>
          <div class="mb-6 flex items-end gap-3">
            <figure class="m-0">
              <img class="neo-photo__crop w-[84px] aspect-[4/5]" :src="shown" alt="" :style="{ objectPosition: position }" />
              <figcaption class="neo-help mt-1.5">{{ __('Thumbnail') }}</figcaption>
            </figure>
            <figure class="m-0">
              <img class="neo-photo__crop w-[146px] aspect-[21/10]" :src="shown" alt="" :style="{ objectPosition: position }" />
              <figcaption class="neo-help mt-1.5">{{ __('Banner') }}</figcaption>
            </figure>
          </div>
        </template>
        <FormControl
          v-model="form.description"
          type="textarea"
          :rows="3"
          :maxlength="500"
          :label="__('Description of the photo')"
          :placeholder="__('Glass carafe with a cork stopper')"
          :description="__('Read aloud to people who cannot see the picture, and by Google.')"
        />
      </div>
    </form>
    <template #rail>
      <p class="neo-eyebrow mb-3 pe-8">{{ __('This photo') }}</p>
      <dl class="m-0">
        <div v-for="[label, value] in facts" :key="label" class="neo-row justify-between">
          <dt>{{ label }}</dt>
          <dd class="m-0 text-end">{{ value }}</dd>
        </div>
      </dl>
      <div class="mt-auto flex flex-col gap-2 pt-4">
        <input ref="picker" type="file" accept="image/*" class="hidden" @change="replace" />
        <Button variant="solid" theme="gray" size="md" type="submit" form="product-photo" :label="__('Save')" :loading="saveAction.loading" :disabled="isUploading">
          <template #suffix><kbd class="neo-key">↵</kbd></template>
        </Button>
        <Button variant="outline" size="md" icon-left="lucide-upload" :label="__('Replace the photo')" :loading="isUploading" @click="picker.click()" />
        <button type="button" class="neo-textlink mx-auto mt-1 !text-ink-red-7" @click="remove">{{ __('Delete') }}</button>
      </div>
    </template>
  </NeoDrawer>
</template>
