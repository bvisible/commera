<script setup>
import { computed } from 'vue'
import { Button, useColorScheme } from 'frappe-ui' //// Neoffice — without Badge: our own pills below
import Thumb from '../Thumb.vue'
import ResponsiveButton from '../ResponsiveButton.vue'
import { isStorefrontPublished } from '../../data/storefront'
import { __ } from '../../data/translation'

const props = defineProps({
  theme: { type: Object, required: true },
  featured: { type: Boolean, default: false },
  activating: { type: Boolean, default: false },
  disabled: { type: Boolean, default: false },
})

//// Neoffice — remove: the delete button of a theme made here.
defineEmits(['activate', 'remove'])

const { resolvedColorScheme } = useColorScheme()

const isBuilder = computed(() => props.theme.theme_type === 'Builder')
const isClassic = computed(() => props.theme.theme_type !== 'Sections' && !isBuilder.value)
const muted = computed(() => isClassic.value && !props.theme.live)
const meta = computed(() => {
  if (isBuilder.value) return __('Built with Frappe Builder · {0}', [props.theme.source])
  return isClassic.value ? props.theme.source : __('Built with sections · {0}', [props.theme.source])
})
const editorRoute = computed(() =>
  props.theme.theme_type === 'Sections' ? { name: 'StorefrontThemeEditor', params: { theme: props.theme.name } } : null,
)
const thumbnail = computed(() =>
  resolvedColorScheme.value === 'dark' && props.theme.thumbnail_dark ? props.theme.thumbnail_dark : props.theme.thumbnail,
)
const imageSize = computed(() => (props.featured ? 'aspect-video w-full sm:w-60' : 'aspect-video w-28 sm:w-40'))
</script>

<template>
  <div
    class="relative flex gap-3 rounded-4 sm:items-center sm:gap-4"
    :class="[
      featured ? 'flex-col px-4 py-5 sm:flex-row' : 'items-center px-4 py-3',
      editorRoute ? 'hover:bg-surface-gray-1' : 'cursor-default',
    ]"
  >
    <Thumb
      v-if="thumbnail"
      :image="thumbnail"
      :size="imageSize"
      class="border border-outline-gray-2 object-top"
      :class="{ 'opacity-50': muted }"
      data-theme-thumbnail
    />
    <span
      v-else
      class="shrink-0 rounded-4 bg-surface-gray-3"
      :class="[imageSize, { 'opacity-50': muted }]"
      aria-hidden="true"
    />
    <!-- //// Neoffice — on a phone the name keeps half the card: the buttons go under it, the state too when it must. -->
    <div class="min-w-0 flex-1 max-sm:min-w-[50%]">
      <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
        <RouterLink
          v-if="editorRoute"
          :to="editorRoute"
          :aria-label="__('Customize {0}', [theme.theme_name])"
          class="truncate text-ink-gray-9 after:absolute after:inset-0 after:rounded-[inherit] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-outline-gray-3"
          :class="featured ? 'neo-rail__title' : 'neo-line__name'"
        >
          <!-- //// Neoffice — neo-rail__title, neo-line__name (here and below): the names in the design system's type. -->
          {{ theme.theme_name }}
        </RouterLink>
        <span
          v-else
          class="truncate"
          :class="[featured ? 'neo-rail__title' : 'neo-line__name', muted ? '!text-ink-gray-5' : 'text-ink-gray-9']"
        >
          {{ theme.theme_name }}
        </span>
        <!-- //// Neoffice — the design system's pill and tag in place of Badge. -->
        <!-- //// Neoffice — the context: alone, the word is another app's. -->
        <span v-if="theme.live" class="neo-pill" :class="isStorefrontPublished ? 'neo-pill--success' : 'neo-pill--muted'">{{ isStorefrontPublished ? __('Live', null, 'Shown in the shop') : __('Current') }}</span>
        <span v-if="isClassic" class="neo-tag neo-tag--sand">{{ __('Classic') }}</span>
      </div>
      <p class="mt-1 truncate text-sm" :class="muted ? 'text-ink-gray-4' : 'text-ink-gray-5'">{{ theme.live && !isStorefrontPublished ? __('Store private') + ' · ' : '' }}{{ meta }}</p>
    </div>
    <!-- //// Neoffice — drawn as the button it is; the whole card stays the link. -->
    <span v-if="editorRoute && featured" class="neo-asbutton max-sm:self-start" aria-hidden="true">{{ __('Customize') }}</span>
    <Button
      v-if="!theme.live && !theme.is_base"
      class="relative z-10"
      :aria-label="__('Switch Theme')"
      :loading="activating"
      :disabled="disabled"
      @click="$emit('activate', theme)"
    >
      <span class="sm:hidden">{{ __('Switch') }}</span>
      <span class="hidden sm:inline">{{ __('Switch Theme') }}</span>
    </Button>
    <!-- //// Neoffice — a theme made here goes; the server says which (can_delete). -->
    <Button
      v-if="theme.can_delete"
      class="relative z-10"
      icon="lucide-trash-2"
      :aria-label="__('Delete {0}', [theme.theme_name])"
      :disabled="disabled"
      data-delete-theme
      @click="$emit('remove', theme)"
    />
    <ResponsiveButton
      v-if="isBuilder && theme.builder_editor_url"
      :label="__('Edit in Builder')"
      icon="lucide-external-link"
      icon-position="right"
      :href="theme.builder_editor_url"
    />
    <!-- //// Neoffice — only on a card that opens and has no button of its own: the others end at the same edge. -->
    <span
      v-if="editorRoute && !featured"
      class="lucide-chevron-right size-4 shrink-0 text-ink-gray-5 rtl:-scale-x-100"
      aria-hidden="true"
    />
  </div>
</template>
