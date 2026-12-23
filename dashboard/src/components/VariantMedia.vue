<script setup>
/**
 * Photos for one color. The first one is the cover: it is what the
 * storefront swaps to when a shopper picks this color.
 */
import { computed, nextTick, ref, watch } from 'vue'
import Draggable from 'vuedraggable'
import { Badge, Button, Dropdown, toast, useFileUpload } from 'frappe-ui'
import ImageFilePickerDialog from './ImageFilePickerDialog.vue'
import ProductPhotoDrawer from './product/ProductPhotoDrawer.vue' // //// Neoffice
import { useAdminAction, trySubmit } from '../data/api'
import { isRtl } from '../data/boot'
import { PLACEHOLDER_OPTION } from '../data/product'
import { useAddVariantPhotos } from '../data/variantPhotos'
import { isOfKind, isUndescribed, notOfKind } from '../data/productMedia' // //// Neoffice
import { __ } from '../data/translation'
import { useIsMobile } from '../utils/useIsMobile'

const props = defineProps({
  variant: { type: Object, required: true },
  // One row among several colors: no big drop zone, only the strip with its add tile.
  compact: { type: Boolean, default: false },
  // Inside a dialog, which shows the site's images in its own body: a dialog never opens another.
  inDialog: { type: Boolean, default: false },
  //// Neoffice — the words of the photos and the point their crops keep (commera.catalog.product_media), what the drawer of one
  //// photo is titled with, and what « Add » offers besides photos. Without `media`, upstream's strip.
  media: { type: Object, default: null },
  title: { type: String, default: '' },
  addChoices: { type: Array, default: () => [] },
})
const emit = defineEmits(['saved', 'choose-files'])

const { upload, isUploading } = useFileUpload()
const { addAction, attachPhotos, addPhotos } = useAddVariantPhotos(() => props.variant)
const removeAction = useAdminAction('catalog.remove_product_image')
const moveAction = useAdminAction('catalog.move_product_image')

const isPlaceholder = computed(() => props.variant.option === PLACEHOLDER_OPTION)

// A phone has no drag and no click: its drop zone says what a thumb does.
const isMobile = useIsMobile()
const dropHint = computed(() => {
  if (isPlaceholder.value) return isMobile.value ? __('Tap to choose photos.') : __('Drop images here or click to choose.')
  return isMobile.value
    ? __('Shown when a shopper picks {0}. Tap to choose photos.', [props.variant.option])
    : __('Shown when a shopper picks {0}. Drop images here or click to choose.', [props.variant.option])
})

const addLabel = computed(() => (isPlaceholder.value ? __('Add photo') : __('Add photos of {0}', [props.variant.option])))

const fileInput = ref(null)
const lastRemoved = ref(null)
const uniquePhotos = () => [...new Set(props.variant.images)]
const photos = ref(uniquePhotos())
watch(() => props.variant.images, () => (photos.value = uniquePhotos()))

async function addFiles(files) {
  lastRemoved.value = null
  const uploaded = []
  for (const file of files) {
    //// Neoffice — upstream sends a dropped PDF, which the server cannot read as a photo.
    if (!isOfKind(file, 'image')) {
      toast.error(notOfKind(file, 'image'))
      continue
    }
    try {
      // Public: these are storefront product photos, not access-controlled files.
      const result = await upload(file, { private: false })
      uploaded.push(result.file_url)
    } catch {
      toast.error(__('Could not upload {0}', [file.name]))
    }
  }
  if (!uploaded.length) return

  if (await addPhotos(uploaded)) emit('saved')
}

const root = ref(null)
const focusAdd = () => root.value?.querySelector('[data-add-photos]')?.focus()
defineExpose({ focusAdd, onDrop })

const choosingFiles = ref(false)
function chooseFiles() {
  if (props.inDialog) emit('choose-files')
  else choosingFiles.value = true
}

function onFilesChosen() {
  lastRemoved.value = null
  emit('saved')
}

const addOptions = computed(() => [
  { label: __('Upload from device'), icon: 'lucide-upload', onClick: () => fileInput.value.click() },
  { label: __('Choose from files'), icon: 'lucide-images', onClick: chooseFiles },
  ...props.addChoices, // //// Neoffice
])

function onFilePicked(event) {
  const files = [...(event.target.files ?? [])]
  event.target.value = ''
  if (files.length) addFiles(files)
}

function onDrop(event) {
  const files = [...(event.dataTransfer?.files ?? [])]
  if (files.length) addFiles(files)
}

async function movePhoto(fileUrl, position) {
  lastRemoved.value = null
  const moved = await trySubmit(moveAction, { style_attribute_variant: props.variant.name, file_url: fileUrl, position })
  if (!moved) {
    photos.value = uniquePhotos()
    return false
  }
  emit('saved')
  return true
}

async function makeCover(fileUrl) {
  if (await movePhoto(fileUrl, 0)) toast.success(__('Cover photo changed'))
}

function onReorder({ moved }) {
  if (moved) movePhoto(moved.element, moved.newIndex)
}

async function shiftPhoto(index, towardsLeft, event) {
  const position = index + (towardsLeft !== isRtl ? -1 : 1)
  if (position < 0 || position >= photos.value.length) return
  const [image] = photos.value.splice(index, 1)
  photos.value.splice(position, 0, image)
  await nextTick()
  event?.target.focus()
  movePhoto(image, position)
}

// Removal saves at once, so the way back sits under the photos: the same file, re-attached at its
// old place. Inline rather than a toast action, because a modal dialog blocks clicks on the toast.

async function undoRemove() {
  const { fileUrl, position } = lastRemoved.value
  if (!(await attachPhotos([fileUrl]))) return
  lastRemoved.value = null
  await trySubmit(moveAction, { style_attribute_variant: props.variant.name, file_url: fileUrl, position })
  emit('saved')
}

async function remove(fileUrl, position) {
  const removed = await trySubmit(removeAction, {
    style_attribute_variant: props.variant.name,
    file_url: fileUrl,
  })
  if (!removed) return
  lastRemoved.value = { fileUrl, position }
  emit('saved')
}

//// Neoffice — the words of a photo and the point to keep, in a drawer; another file in its place keeps both.
const describing = ref(false)
const described = ref('')
function describe(image) {
  described.value = image
  describing.value = true
}
const replaceAction = useAdminAction('product_sheet.save_product_photo') // //// Neoffice
const replaceInput = ref(null)
let replaced = ''
function chooseReplacement(image) {
  replaced = image
  replaceInput.value.click()
}
async function onReplacementPicked(event) {
  const [file] = event.target.files ?? []
  event.target.value = ''
  if (!file) return
  if (!isOfKind(file, 'image')) return toast.error(notOfKind(file, 'image')) // //// Neoffice
  lastRemoved.value = null
  let fileUrl
  try {
    fileUrl = (await upload(file, { private: false })).file_url
  } catch {
    return toast.error(__('Could not upload {0}', [file.name]))
  }
  if (!(await trySubmit(replaceAction, { style_attribute_variant: props.variant.name, file_url: replaced, replaced_by: fileUrl }))) return
  toast.success(__('Photo replaced'))
  emit('saved')
}
//// Neoffice

function photoActions(image, index) {
  const isFirst = index === 0
  const isLast = index === photos.value.length - 1
  return [
    props.media && { label: __('Describe and crop'), icon: 'lucide-crop', onClick: () => describe(image) }, // //// Neoffice
    props.media && { label: __('Replace'), icon: 'lucide-image-up', onClick: () => chooseReplacement(image) }, // //// Neoffice
    !isFirst && { label: __('Make cover'), icon: 'lucide-star', onClick: () => makeCover(image) },
    !(isRtl ? isLast : isFirst) && { label: __('Move left'), icon: 'lucide-arrow-left', onClick: () => shiftPhoto(index, true) },
    !(isRtl ? isFirst : isLast) && { label: __('Move right'), icon: 'lucide-arrow-right', onClick: () => shiftPhoto(index, false) },
    { label: __('Delete'), icon: 'lucide-trash-2', theme: 'red', onClick: () => remove(image, index) }, // //// Neoffice — red, as every delete
  ].filter(Boolean)
}
</script>

<template>
  <div ref="root">
    <input ref="replaceInput" type="file" accept="image/*" class="hidden" @change="onReplacementPicked" /><!-- //// Neoffice -->
    <input ref="fileInput" type="file" accept="image/*" multiple class="hidden" @change="onFilePicked" />
    <div v-if="!variant.images.length && !compact" class="flex flex-col items-center gap-2">
      <button
        data-add-photos
        class="flex min-h-20 w-full flex-col items-center justify-center gap-2 rounded-4 border border-dashed border-outline-gray-2 px-4 py-4 text-center hover:bg-surface-gray-1"
        :disabled="isUploading"
        @click="fileInput.click()"
        @dragover.prevent
        @drop.prevent="onDrop"
      >
        <span class="grid size-8 shrink-0 place-content-center rounded-full bg-surface-gray-2">
          <span
            :class="isUploading ? 'lucide-loader-2 animate-spin' : 'lucide-image-plus'"
            class="size-4 text-ink-gray-6"
            aria-hidden="true"
          />
        </span>
        <span>
          <span class="block text-base-medium text-ink-gray-8">
            <template v-if="isUploading">{{ __('Uploading…') }}</template>
            <template v-else-if="isPlaceholder">{{ __('Add photos') }}</template>
            <template v-else>{{ __('Add photos of {0}', [variant.option]) }}</template>
          </span>
          <span class="block text-p-sm text-ink-gray-6">{{ dropHint }}</span>
        </span>
      </button>
      <Button
        variant="ghost"
        icon-left="lucide-images"
        :label="__('Choose from files')"
        :disabled="isUploading"
        @click="chooseFiles"
      />
      <!-- //// Neoffice — a product may have a film before its first photo. -->
      <Button v-for="choice in addChoices" :key="choice.label" variant="ghost" :icon-left="choice.icon" :label="choice.label" @click="choice.onClick" />
      <div v-if="$slots.films" class="flex w-full flex-wrap gap-2"><slot name="films" /></div>
      <!-- //// -->
    </div>
    <Draggable
      v-else
      v-model="photos"
      :item-key="(image) => image"
      class="flex flex-wrap gap-2"
      ghost-class="opacity-50"
      :animation="150"
      :delay="200"
      :delay-on-touch-only="true"
      @change="onReorder"
      @dragover.prevent
      @drop.prevent="onDrop"
    >
      <template #item="{ element: image, index }">
        <!-- //// Neoffice — the photo, and under it what it is missing. -->
        <div class="w-20">
        <div
          class="group relative size-20 cursor-grab overflow-hidden rounded-4 border border-outline-gray-1 bg-surface-gray-2"
          @keydown.alt.left.prevent="shiftPhoto(index, true, $event)"
          @keydown.alt.right.prevent="shiftPhoto(index, false, $event)"
        >
          <img :src="image" class="size-full object-cover" alt="" draggable="false" />
          <Badge v-if="index === 0" class="absolute bottom-1 start-1" :label="__('Cover', null, 'The first photo of a product')" theme="gray" variant="solid" size="sm" /><!-- //// Neoffice — with its sense: another app translates the bare word as a lid -->
          <!-- Touch has no hover, so on a phone the menu is visible from the start; from sm up it
               shows on hover and on keyboard focus, never invisible while focused. -->
          <Dropdown :options="photoActions(image, index)">
            <Button
              class="absolute end-1 top-1 opacity-100 transition-opacity sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
              size="sm"
              variant="outline"
              icon="lucide-ellipsis"
              :label="__('Photo actions')"
              aria-keyshortcuts="Alt+ArrowLeft Alt+ArrowRight"
            />
          </Dropdown>
        </div>
          <!-- //// Neoffice -->
          <button v-if="isUndescribed(media, image)" type="button" class="neo-textlink mx-auto mt-1 block !text-[12.5px]" @click="describe(image)">
            {{ __('To describe', null, 'A photo without words') }}
          </button>
        </div>
      </template>

      <template #footer>
        <slot name="films" /><!-- //// Neoffice — the shop shows the films after the photos. -->
        <Dropdown :options="addOptions">
          <button
            data-add-photos
            class="grid size-20 place-content-center rounded-4 border border-dashed border-outline-gray-2 text-ink-gray-6 hover:bg-surface-gray-1"
            :aria-label="addLabel"
            :disabled="isUploading"
          >
            <span class="flex flex-col items-center gap-1">
              <span :class="isUploading ? 'lucide-loader-2 animate-spin' : 'lucide-plus'" class="size-5" aria-hidden="true" />
              <span class="text-sm">{{ isUploading ? __('Uploading…') : __('Add') }}</span>
            </span>
          </button>
        </Dropdown>
      </template>
    </Draggable>
    <p v-if="lastRemoved" class="mt-2 flex items-center gap-2 text-p-sm text-ink-gray-6" aria-live="polite">
      {{ __('Photo removed.') }}
      <Button size="sm" variant="ghost" :label="__('Undo')" :loading="addAction.loading" @click="undoRemove" />
    </p>
    <ImageFilePickerDialog
      v-if="!inDialog"
      v-model:open="choosingFiles"
      :variant="variant"
      :title="isPlaceholder ? __('Add photos') : addLabel"
      :return-focus="focusAdd"
      @saved="onFilesChosen"
    />
    <!-- //// Neoffice -->
    <ProductPhotoDrawer
      v-if="media"
      v-model:open="describing"
      :page="variant.name"
      :title="title"
      :media="media"
      :image="described"
      @saved="emit('saved')"
      @remove="remove($event.image, $event.index)"
    />
  </div>
</template>
