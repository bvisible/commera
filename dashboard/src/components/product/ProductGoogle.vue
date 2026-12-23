<!-- //// Neoffice — added file (no upstream equivalent).
     What Google shows of the product (design board 24). A product with several pages (one a colour) has them one at a time. -->
<script setup>
import { computed, ref } from 'vue'
import { FormControl, Switch } from 'frappe-ui'
import NoraIcon from '../NoraIcon.vue'
import ProductSection from './ProductSection.vue'
import { canUseNora } from '../../data/boot'
import { openNora } from '../../data/nora'
import { GOOGLE_TEXT, GOOGLE_TITLE, googleDefaults } from '../../data/productSheet'
import { __ } from '../../data/translation'

const props = defineProps({
  draft: { type: Object, required: true },
  google: { type: Object, required: true },
  // The title as saved: a page that shows it takes the one being typed.
  title: { type: String, required: true },
})

const pages = computed(() => props.draft.google_pages)
const shown = ref(pages.value[0].name)
const page = computed(() => pages.value.find((row) => row.name === shown.value) ?? pages.value[0])
const stored = computed(() => props.google.google_pages.find((row) => row.name === page.value.name) ?? {})
const options = computed(() => props.google.google_pages.map((row) => ({ label: row.option, value: row.name })))

const store = computed(() => props.google.site?.name ?? '')
const host = computed(() => String(props.google.site?.address ?? '').replace(/^https?:\/\//, '').replace(/\/$/, ''))
const defaults = computed(() =>
  googleDefaults({
    title: stored.value.shown_title && stored.value.shown_title !== props.title ? stored.value.shown_title : props.draft.title,
    description: props.draft.description,
    store: store.value,
  }),
)
const result = computed(() => ({
  title: page.value.title.trim() || defaults.value.title,
  description: page.value.description.trim() || defaults.value.description,
}))
const isVisible = computed({
  get: () => !page.value.hidden,
  set: (value) => (page.value.hidden = !value),
})

const count = (text) => text.trim().length
const askNora = () =>
  openNora(
    __('Propose a title of {0} characters at most and a description of {1} at most for Google, for the product « {2} » ({3}). Change nothing: show them to me.', [
      GOOGLE_TITLE,
      GOOGLE_TEXT,
      props.draft.title,
      page.value.route,
    ]),
  )
</script>

<template>
  <ProductSection id="product-google" :title="__('In Google')" :hint="__('Empty, the title and the description come from the page.')">
    <template v-if="canUseNora" #actions>
      <button type="button" class="neo-textlink inline-flex items-center gap-1.5" @click="askNora">
        <NoraIcon />{{ __('Propose both texts') }}
      </button>
    </template>

    <FormControl v-if="pages.length > 1" v-model="shown" class="mb-4 max-w-64" type="select" :label="__('Page')" :options="options" />

    <div class="neo-google" aria-live="polite">
      <div class="flex items-center gap-2.5">
        <span class="neo-google__mark" aria-hidden="true">{{ store.trim().charAt(0).toUpperCase() }}</span>
        <span class="min-w-0">
          <span class="neo-google__store">{{ store }}</span>
          <span class="neo-google__address" dir="ltr">{{ `${host} › products › ${page.route}` }}</span>
        </span>
      </div>
      <p class="neo-google__title">{{ result.title }}</p>
      <p class="neo-google__text">{{ result.description }}</p>
    </div>

    <div class="mt-4 space-y-4">
      <div>
        <div class="mb-1.5 flex items-baseline justify-between gap-3">
          <label class="text-sm text-ink-gray-6" for="product-google-title">{{ __('Title') }}</label>
          <span class="text-sm tabular-nums" :class="count(page.title) > GOOGLE_TITLE ? 'text-ink-amber-7' : 'text-ink-gray-6'">
            {{ __('{0} of {1}', [count(page.title), GOOGLE_TITLE]) }}
          </span>
        </div>
        <FormControl id="product-google-title" v-model="page.title" maxlength="140" :placeholder="defaults.title" />
      </div>
      <div>
        <div class="mb-1.5 flex items-baseline justify-between gap-3">
          <label class="text-sm text-ink-gray-6" for="product-google-text">{{ __('Description') }}</label>
          <span class="text-sm tabular-nums" :class="count(page.description) > GOOGLE_TEXT ? 'text-ink-amber-7' : 'text-ink-gray-6'">
            {{ __('{0} of {1}', [count(page.description), GOOGLE_TEXT]) }}
          </span>
        </div>
        <FormControl id="product-google-text" v-model="page.description" type="textarea" :rows="2" :placeholder="defaults.description" />
      </div>
      <FormControl
        v-model="page.route"
        class="neo-page-address"
        :label="__('Address')"
        :description="__('If you change it, the former address leads to the new one.')"
      >
        <template #prefix><span class="text-ink-gray-5" dir="ltr">/products/</span></template>
      </FormControl>
    </div>

    <div class="neo-row mt-4 !pb-0">
      <span class="min-w-0 flex-1">
        <span id="product-google-visible" class="neo-line__name block">{{ __('Visible in Google') }}</span>
        <span class="neo-help block">{{ __('Off: the product stays on sale, but search engines do not show it.') }}</span>
      </span>
      <Switch v-model="isVisible" aria-labelledby="product-google-visible" />
    </div>
  </ProductSection>
</template>

<style scoped>
/* Google's own letters and colours: what the shopper will read, not a part of the dashboard. */
.neo-google {
  padding: 16px;
  border: 1px solid var(--outline-gray-2);
  border-radius: 12px;
  background: #fff;
  font-family: Arial, Helvetica, sans-serif;
  color: #4d5156;
  overflow-wrap: anywhere;
}
.neo-google__mark {
  display: grid;
  place-items: center;
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: #f1f3f4;
  color: #202124;
  font-size: 12px;
  font-weight: 700;
}
.neo-google__store {
  display: block;
  color: #202124;
  font-size: 14px;
  line-height: 1.3;
}
.neo-google__address {
  display: block;
  font-size: 12px;
  line-height: 1.3;
}
.neo-google__title {
  margin: 8px 0 2px;
  color: #1a0dab;
  font-size: 20px;
  line-height: 1.3;
}
.neo-google__text {
  margin: 0;
  font-size: 14px;
  line-height: 1.55;
}
:root[data-theme='dark'] .neo-google {
  background: #202124;
  color: #bdc1c6;
}
:root[data-theme='dark'] .neo-google__mark {
  background: #303134;
  color: #e8eaed;
}
:root[data-theme='dark'] .neo-google__store {
  color: #dadce0;
}
:root[data-theme='dark'] .neo-google__title {
  color: #8ab4f8;
}
</style>
