<!-- //// Neoffice — added file (no upstream equivalent).
     The picture, the text and the Google texts at the top of a category's page, or of a brand's (design board 24). -->
<script setup>
import { computed, ref, watch } from 'vue'
import { Button, FormControl, LoadingIndicator, toast, useFileUpload } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import RichTextField from '../RichTextField.vue'
import { trySubmit, useAdminAction, useAdminRead } from '../../data/api'
import { googleResult, pageChanges, pageForm, shownText } from '../../data/categoryPage'
import { GOOGLE_TEXT, GOOGLE_TITLE } from '../../data/productSheet'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

const props = defineProps({
  // The name of the category or of the brand in the ERP, and the name the shop gives it.
  category: { type: String, default: '' },
  brand: { type: String, default: '' },
  title: { type: String, required: true },
})
const emit = defineEmits(['saved'])
const open = defineModel('open', { type: Boolean, required: true })

const kind = props.brand ? 'brand' : 'category'
const key = () => ({ [kind]: props[kind] })
const words = {
  category: {
    read: 'category_page.get_category_page',
    save: 'category_page.save_category_page',
    eyebrow: __('Category'),
    picture: __('Picture at the top of the page'),
    unsaved: __('The changes to this category have not been saved.'),
    noPage: __('It has no page yet: it is hidden, or no product is filed under it.'),
  },
  brand: {
    read: 'brand_page.get_brand_page',
    save: 'brand_page.save_brand_page',
    eyebrow: __('Brand', null, 'The brand of a product'),
    picture: __('Logo'),
    unsaved: __('The changes to this brand have not been saved.'),
    noPage: __('It has no page yet: none of its products is online.'),
  },
}[kind]

const request = useAdminRead(words.read, {
  immediate: false,
  params: key,
  onError: () => (open.value = false),
})
const page = ref(null)
const form = ref(pageForm(null))
watch(open, async (isOpen) => {
  if (!isOpen) return
  page.value = null
  const asked = props[kind]
  const read = await request.execute()
  if (!read || asked !== props[kind] || !open.value) return
  form.value = pageForm(read)
  page.value = read
})

const changes = computed(() => (page.value ? pageChanges(form.value, page.value) : {}))
const isDirty = computed(() => Object.keys(changes.value).length > 0)
const text = computed(() => (page.value ? shownText(form.value, page.value) : ''))
const google = computed(() => googleResult(form.value, page.value))
const host = computed(() => String(page.value.site.address ?? '').replace(/^https?:\/\//, '').replace(/\/$/, ''))
const count = (value) => value.trim().length

const { upload, isUploading } = useFileUpload()
const picker = ref(null)
async function choose(event) {
  const [file] = event.target.files ?? []
  event.target.value = ''
  if (!file) return
  try {
    form.value.image = (await upload(file, { private: false })).file_url
  } catch {
    toast.error(__('Could not upload {0}', [file.name]))
  }
}

const saveAction = useAdminAction(words.save)
async function save() {
  if (!page.value || saveAction.loading || isUploading.value) return
  if (!isDirty.value) return (open.value = false)
  if (!(await trySubmit(saveAction, { ...key(), ...changes.value }))) return
  open.value = false
  toast.success(__('Saved'))
  emit('saved')
}

const view = () => window.open(page.value.address, '_blank', 'noopener')

async function beforeClose() {
  if (!isDirty.value) return true
  return askConfirm({
    title: __('Discard unsaved changes?'),
    message: words.unsaved,
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
}
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="words.eyebrow" :title="title" :before-close="beforeClose">
    <div v-if="!page" class="grid h-40 place-items-center"><LoadingIndicator class="size-5 text-ink-gray-5" /></div>
    <form v-else id="category-page" class="space-y-7" novalidate @submit.prevent="save">
      <section>
        <p class="neo-eyebrow mb-3">{{ words.picture }}</p>
        <input ref="picker" type="file" accept="image/*" class="hidden" @change="choose" />
        <template v-if="form.image">
          <img :src="form.image" alt="" class="aspect-[19/6] w-full rounded-5" :class="kind === 'brand' ? 'bg-white object-contain p-3' : 'object-cover'" />
          <div class="mt-3 flex items-center gap-2">
            <Button variant="outline" size="md" icon-left="lucide-image" :label="__('Change', null, 'Another picture in its place')" :loading="isUploading" @click="picker.click()" />
            <Button variant="ghost" size="md" :label="__('Remove', null, 'A picture')" :disabled="isUploading" @click="form.image = ''" />
          </div>
        </template>
        <button
          v-else
          type="button"
          class="grid aspect-[19/6] w-full place-items-center rounded-5 border border-dashed border-outline-gray-3 text-ink-gray-6 hover:border-outline-gray-5"
          :disabled="isUploading"
          @click="picker.click()"
        >
          <span class="flex items-center gap-2">
            <LoadingIndicator v-if="isUploading" class="size-4" />
            <span v-else class="lucide-image size-4" aria-hidden="true" />{{ __('Add a picture') }}
          </span>
        </button>
        <p v-if="page.has_slides" class="neo-help mt-2">{{ __('This category has a slideshow: the page shows it instead of the picture.') }}</p>
      </section>

      <section>
        <p id="category-page-text" class="neo-eyebrow mb-3">{{ __('Text', null, 'Of a category') }}</p>
        <RichTextField v-if="page.is_formatted" v-model="form.html" min-height="min-h-28" />
        <FormControl v-else v-model="form.text" type="textarea" :rows="4" aria-labelledby="category-page-text" />
      </section>

      <section class="space-y-4">
        <p class="neo-eyebrow m-0">{{ __('In Google') }}</p>
        <div>
          <div class="mb-1.5 flex items-baseline justify-between gap-3">
            <label class="text-sm text-ink-gray-6" for="category-google-title">{{ __('Title') }}</label>
            <span class="text-sm tabular-nums" :class="count(form.seo_title) > GOOGLE_TITLE ? 'text-ink-amber-7' : 'text-ink-gray-6'">
              {{ __('{0} of {1}', [count(form.seo_title), GOOGLE_TITLE]) }}
            </span>
          </div>
          <FormControl id="category-google-title" v-model="form.seo_title" maxlength="140" :placeholder="googleResult({ ...form, seo_title: '' }, page).title" />
        </div>
        <div>
          <div class="mb-1.5 flex items-baseline justify-between gap-3">
            <label class="text-sm text-ink-gray-6" for="category-google-text">{{ __('Description') }}</label>
            <span class="text-sm tabular-nums" :class="count(form.seo_description) > GOOGLE_TEXT ? 'text-ink-amber-7' : 'text-ink-gray-6'">
              {{ __('{0} of {1}', [count(form.seo_description), GOOGLE_TEXT]) }}
            </span>
          </div>
          <FormControl
            id="category-google-text"
            v-model="form.seo_description"
            type="textarea"
            :rows="2"
            :placeholder="googleResult({ ...form, seo_description: '' }, page).description"
          />
        </div>
      </section>
    </form>
    <template #rail>
      <template v-if="page">
        <p class="neo-eyebrow mb-3 pe-8">{{ __('What the shopper sees') }}</p>
        <div class="neo-category-page">
          <img v-if="form.image && kind === 'brand'" :src="form.image" alt="" class="ms-4 mt-3 h-12 max-w-[10rem] object-contain" />
          <img v-else-if="form.image && !page.has_slides" :src="form.image" alt="" class="aspect-[24/7] w-full object-cover" />
          <div class="px-4 py-3">
            <p class="neo-category-page__name">{{ page.title }}</p>
            <p v-if="text" class="neo-category-page__text line-clamp-3" dir="auto">{{ text }}</p>
          </div>
        </div>
        <p class="neo-eyebrow mb-3 mt-6">{{ __('In Google') }}</p>
        <div class="neo-category-google" aria-live="polite">
          <p class="neo-category-google__address" dir="ltr">{{ `${host} › ${page.handle}` }}</p>
          <p class="neo-category-google__title">{{ google.title }}</p>
          <p class="neo-category-google__text line-clamp-3">{{ google.description }}</p>
        </div>
      </template>
      <div class="mt-auto flex flex-col gap-2 pt-4">
        <Button variant="solid" theme="gray" size="md" type="submit" form="category-page" :label="__('Save')" :loading="saveAction.loading" :disabled="!page || isUploading">
          <template #suffix><kbd class="neo-key">↵</kbd></template>
        </Button>
        <Button v-if="page?.address" variant="outline" size="md" icon-right="lucide-external-link" :label="__('View the page')" @click="view" />
        <p v-else-if="page" class="neo-help m-0 text-center">{{ words.noPage }}</p>
      </div>
    </template>
  </NeoDrawer>
</template>

<style scoped>
/* The shop's page and Google's result: their own letters and colours, not a part of the dashboard. */
.neo-category-page,
.neo-category-google {
  overflow: hidden;
  border: 1px solid var(--outline-gray-2);
  border-radius: 10px;
  background: #fff;
  color: #4d5156;
  font-family: Arial, Helvetica, sans-serif;
  font-size: 14px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.neo-category-page__name {
  margin: 0 0 4px;
  color: #171717;
  font-size: 19px;
  font-weight: 700;
  line-height: 1.3;
}
.neo-category-page__text,
.neo-category-google__text,
.neo-category-google__address {
  margin: 0;
}
.neo-category-google {
  padding: 12px 16px;
}
.neo-category-google__address {
  font-size: 12px;
}
.neo-category-google__title {
  margin: 4px 0;
  color: #1a0dab;
  font-size: 18px;
  line-height: 1.3;
}
:root[data-theme='dark'] .neo-category-page,
:root[data-theme='dark'] .neo-category-google {
  background: #202124;
  color: #bdc1c6;
}
:root[data-theme='dark'] .neo-category-page__name {
  color: #e8eaed;
}
:root[data-theme='dark'] .neo-category-google__title {
  color: #8ab4f8;
}
</style>
