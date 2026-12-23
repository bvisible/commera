<script setup>
import { computed, ref } from 'vue'
import VariantMedia from '../VariantMedia.vue'
import ProductSection from './ProductSection.vue'
import ProductVideos from './ProductVideos.vue' // //// Neoffice
import { productOptions } from '../../data/product'
import { __ } from '../../data/translation'

const props = defineProps({ product: { type: Object, required: true } })
const emit = defineEmits(['saved'])

// A product with no color (sizes only, or no options at all) has one placeholder variant holding
// its photos: one strip, with no row label naming the placeholder.
const hasColors = computed(() => productOptions(props.product).options.length > 0)
const isCompact = computed(() => props.product.variants.length > 1)

//// Neoffice — a video too
const hint = computed(() =>
  hasColors.value
    ? __('Each {0} has its own photos, the first one being its cover. A video goes after the photos and never starts by itself. Both save as you add them.', [
        __(props.product.option_attribute).toLowerCase(),
      ])
    : __('The first photo is the cover. A video goes after the photos and never starts by itself. Both save as you add them.'), // //// Neoffice
)

//// Neoffice — the films are those of the product: in the strip of its photos when it has one, on a row of their own under the
//// colours otherwise.
const videos = computed(() => props.product.sheet.videos ?? [])
const films = ref(null)
const setFilms = (component) => (films.value = component)
const addVideo = { label: __('Add a video'), icon: 'lucide-circle-play', onClick: () => films.value?.add() }
//// Neoffice

const mediaByVariant = {}
const dropTarget = ref(null)
// Reordering photos drags too, so only a drag that carries files makes a row a drop target.
const isFileDrag = (event) => event.dataTransfer?.types.includes('Files')

function dragOver(variantName, event) {
  if (!isFileDrag(event)) return
  event.preventDefault()
  dropTarget.value = variantName
}

function dragLeave(event) {
  if (!event.currentTarget.contains(event.relatedTarget)) dropTarget.value = null
}

// The photo strip handles a drop on itself first; the rest of the row passes the files to it.
function drop(variantName, event) {
  dropTarget.value = null
  if (event.defaultPrevented || !isFileDrag(event)) return
  event.preventDefault()
  mediaByVariant[variantName]?.onDrop(event)
}
</script>

<template>
  <ProductSection id="product-photos" :title="__('Photos and videos')" :hint="hint"><!-- //// Neoffice — and the films -->
    <!-- With several colors each row is a compact strip: a drop zone per color filled the first
         phone screen. One strip keeps the large drop zone while it is empty. -->
    <!-- -mx-4 px-4 runs each row's rule over the section's px-4 to the card edges, as the Options and
         Variants rows rule, while the content keeps its inset. -->
    <div class="divide-y divide-outline-gray-1">
      <div
        v-for="variant in product.variants"
        :key="variant.name"
        class="-mx-4 flex items-start gap-3 px-4 py-3 transition-colors first:pt-0 last:pb-0"
        :class="{ 'bg-surface-gray-2': dropTarget === variant.name }"
        @dragover="dragOver(variant.name, $event)"
        @dragleave="dragLeave"
        @drop="drop(variant.name, $event)"
      >
        <span v-if="hasColors" class="flex h-20 w-20 shrink-0 items-center text-base text-ink-gray-6 sm:w-24">
          <span class="truncate" :title="variant.option">{{ variant.option }}</span>
        </span>
        <!-- //// Neoffice — media, title and add-choices: see VariantMedia.vue -->
        <VariantMedia
          :ref="(media) => (mediaByVariant[variant.name] = media)"
          class="min-w-0 flex-1"
          :variant="variant"
          :compact="isCompact"
          :media="product.media[variant.name]"
          :title="hasColors ? `${product.title} · ${variant.option}` : product.title"
          :add-choices="isCompact ? [] : [addVideo]"
          @saved="emit('saved')"
        >
          <!-- //// Neoffice -->
          <template v-if="!isCompact" #films>
            <ProductVideos :ref="setFilms" :item="product.id" :videos="videos" @saved="emit('saved')" />
          </template>
        </VariantMedia><!-- //// Neoffice -->
      </div>
      <!-- //// Neoffice — the films hold for every colour. -->
      <div v-if="isCompact" class="-mx-4 flex items-start gap-3 px-4 py-3 last:pb-0">
        <span class="flex h-20 w-20 shrink-0 items-center text-base text-ink-gray-6 sm:w-24">{{ __('Videos') }}</span>
        <div class="flex min-w-0 flex-1 flex-wrap gap-2">
          <ProductVideos :ref="setFilms" :item="product.id" :videos="videos" @saved="emit('saved')" />
          <button
            type="button"
            class="grid size-20 place-content-center rounded-4 border border-dashed border-outline-gray-2 text-ink-gray-6 hover:bg-surface-gray-1"
            :aria-label="__('Add a video')"
            @click="films?.add()"
          >
            <span class="flex flex-col items-center gap-1">
              <span class="lucide-plus size-5" aria-hidden="true" />
              <span class="text-sm">{{ __('Add') }}</span>
            </span>
          </button>
        </div>
      </div>
    </div>
  </ProductSection>
</template>
