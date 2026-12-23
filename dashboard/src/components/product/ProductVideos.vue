<!-- //// Neoffice — added file (no upstream equivalent).
     The films of a product (design board 22), after its photos as the shop's gallery shows them. Saved as they are added. -->
<script setup>
import { computed, ref } from 'vue'
import { Button, Dropdown, FormControl, TabButtons, toast, useFileUpload } from 'frappe-ui'
import NeoQuestion from '../neo/NeoQuestion.vue'
import { trySubmit, useAdminAction } from '../../data/api'
import { isOfKind, notOfKind } from '../../data/productMedia'
import { isWebAddress, movedRow } from '../../data/productSheet'
import { __ } from '../../data/translation'
import { useDraftWindow } from './draftWindow'

const props = defineProps({
  item: { type: String, required: true },
  videos: { type: Array, required: true },
})
const emit = defineEmits(['saved'])

const blank = () => ({ title: '', url: '', poster: '' })
const isOpen = ref(false)
const at = ref(-1)
const form = ref(blank())
const from = ref('web')
const { opened, beforeClose } = useDraftWindow(form)
const wasTried = ref(false)
const addressError = computed(() =>
  wasTried.value && from.value === 'web' && !isWebAddress(form.value.url) ? __('Enter the full address of the page, as the browser shows it: https://…') : '',
)
const isNew = computed(() => at.value < 0)
const fileName = computed(() => decodeURIComponent(form.value.url.split('/').pop() ?? ''))
const isFile = (url) => url.startsWith('/files/')

function edit(index = -1) {
  at.value = index
  form.value = { ...blank(), ...(props.videos[index] ?? {}) }
  from.value = isFile(form.value.url) ? 'file' : 'web'
  wasTried.value = false
  opened()
  isOpen.value = true
}
defineExpose({ add: () => edit() })

function changeSource(source) {
  if (source === from.value) return
  from.value = source
  form.value.url = ''
}

const { upload, isUploading } = useFileUpload()
async function pick(field, event) {
  const [file] = event.target.files ?? []
  event.target.value = ''
  if (!file) return
  const kind = field === 'poster' ? 'image' : 'video'
  if (!isOfKind(file, kind)) return toast.error(notOfKind(file, kind))
  try {
    form.value[field] = (await upload(file, { private: false })).file_url
  } catch (error) {
    toast.error(__('Could not upload {0}', [file.name]), { description: error?.messages?.[0] })
  }
}
const videoPicker = ref(null)
const posterPicker = ref(null)

const saveAction = useAdminAction('product_sheet.save_product_sheet')
async function write(videos) {
  if (!(await trySubmit(saveAction, { item_template: props.item, sheet: { videos } }))) return false
  emit('saved')
  return true
}
async function keep() {
  wasTried.value = true
  if (addressError.value) return
  const row = { ...form.value, title: form.value.title.trim(), url: form.value.url.trim() }
  const rows = isNew.value ? [...props.videos, row] : props.videos.map((each, index) => (index === at.value ? row : each))
  if (!(await write(rows))) return
  isOpen.value = false
  toast.success(isNew.value ? __('Video added') : __('Saved'))
}
const actions = (index) =>
  [
    { label: __('Edit'), icon: 'lucide-pencil', onClick: () => edit(index) },
    index > 0 && { label: __('Move earlier'), icon: 'lucide-arrow-up', onClick: () => write(movedRow(props.videos, index, -1)) },
    index < props.videos.length - 1 && { label: __('Move later'), icon: 'lucide-arrow-down', onClick: () => write(movedRow(props.videos, index, 1)) },
    { label: __('Delete'), icon: 'lucide-trash-2', theme: 'red', onClick: () => write(props.videos.filter((_row, each) => each !== index)) },
  ].filter(Boolean)
</script>

<template>
  <div class="contents">
    <div v-for="(video, index) in videos" :key="`${video.url}-${index}`" class="group relative size-20 overflow-hidden rounded-4 border border-outline-gray-1 bg-surface-gray-2">
      <img v-if="video.poster" :src="video.poster" alt="" class="size-full object-cover" />
      <button type="button" class="absolute inset-0 grid place-content-center" :aria-label="__('Edit {0}', [video.title || __('Video')])" :title="video.title" @click="edit(index)">
        <span class="neo-play"><span class="lucide-play size-3.5" aria-hidden="true" /></span>
      </button>
      <Dropdown :options="actions(index)">
        <Button
          class="absolute end-1 top-1 opacity-100 transition-opacity sm:opacity-0 sm:group-focus-within:opacity-100 sm:group-hover:opacity-100"
          size="sm"
          variant="outline"
          icon="lucide-ellipsis"
          :label="__('Video actions')"
        />
      </Dropdown>
    </div>
    <NeoQuestion
      v-model:open="isOpen"
      :eyebrow="__('Photos and videos')"
      :title="isNew ? __('Add a video') : __('Edit the video')"
      :action="isNew ? __('Add') : __('Save')"
      :loading="saveAction.loading"
      :disabled="!form.url.trim() || isUploading"
      :before-close="beforeClose"
      @submit="keep"
    >
      <div class="space-y-4">
        <TabButtons
          :model-value="from"
          :options="[
            { label: __('An address'), value: 'web' },
            { label: __('A file'), value: 'file' },
          ]"
          @update:model-value="changeSource"
        />
        <FormControl v-if="from === 'web'" v-model="form.url" type="text" inputmode="url" autocapitalize="off" spellcheck="false" :label="__('Address of the video')" placeholder="https://www.youtube.com/watch?v=" :description="__('A YouTube or Vimeo video plays in the gallery. Any other page opens in a new tab.')" :error="addressError" required />
        <div v-else class="flex flex-wrap items-center gap-3">
          <input ref="videoPicker" type="file" accept="video/mp4,video/webm,video/quicktime" class="hidden" @change="pick('url', $event)" />
          <Button variant="outline" icon-left="lucide-upload" :label="form.url ? __('Choose another file') : __('Choose a file')" :loading="isUploading" @click="videoPicker.click()" />
          <span v-if="form.url" class="neo-line__meta min-w-0 break-words">{{ fileName }}</span>
        </div>
        <FormControl v-model="form.title" :label="__('Title')" :placeholder="__('How it is blown')" />
        <div>
          <p class="neo-label mb-1.5">{{ __('Waiting picture') }}</p>
          <div class="flex items-center gap-3">
            <img v-if="form.poster" :src="form.poster" alt="" class="h-14 w-20 rounded-4 border border-outline-gray-1 object-cover" />
            <input ref="posterPicker" type="file" accept="image/*" class="hidden" @change="pick('poster', $event)" />
            <Button variant="outline" icon-left="lucide-image-plus" :label="form.poster ? __('Change') : __('Choose an image')" @click="posterPicker.click()" />
            <button v-if="form.poster" type="button" class="neo-textlink" @click="form.poster = ''">{{ __('Remove') }}</button>
          </div>
          <p class="neo-help mt-1.5">{{ __('Shown until the buyer presses play: a video never starts by itself.') }}</p>
        </div>
      </div>
    </NeoQuestion>
  </div>
</template>
