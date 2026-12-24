<script setup>
import { computed, onMounted, ref } from 'vue'
import { Button, Skeleton, dialog, toast } from 'frappe-ui'
import AppPageHeader from '../../components/AppPageHeader.vue'
import PageBody from '../../components/PageBody.vue'
import EmptyState from '../../components/EmptyState.vue'
import ThemeRow from '../../components/storefront/ThemeRow.vue'
import NewBuilderThemeDialog from '../../components/storefront/NewBuilderThemeDialog.vue'
import { useTheme } from '../../data/theme'
import { captureMissingThumbnails } from '../../data/storePreview'
import { errorMessage } from '../../data/errors'
import { __ } from '../../data/translation'
import { useCreateQuery } from '../../utils/useCreateQuery'

//// Neoffice — remove: the delete button's call.
const { themes, loadError, loading, builderInstalled, load, activate, remove } = useTheme()

onMounted(async () => {
  await load()
  captureMissingThumbnails(themes.value, load)
})

const activatingName = ref(null)
const creatingTheme = ref(false)
useCreateQuery(() => (creatingTheme.value = true))

const liveTheme = computed(() => themes.value.find((theme) => theme.live) ?? null)
const libraryThemes = computed(() => themes.value.filter((theme) => !theme.live && !theme.is_base))

function confirmActivate(theme) {
  const previous = liveTheme.value?.theme_name
  dialog.confirm({
    title: __('Switch to {0}?', [theme.theme_name]),
    message: previous
      ? __('Shoppers see {0} straight away. {1} moves to the theme library and keeps all its changes.', [theme.theme_name, previous])
      : __('Shoppers see {0} straight away.', [theme.theme_name]),
    confirmLabel: __('Switch Theme'),
    cancelLabel: __('Cancel'), //// Neoffice — frappe-ui's own default is an English word it never translates.
    onConfirm: async () => {
      activatingName.value = theme.name
      try {
        if (await activate(theme.name)) toast.success(__('{0} is now the live theme', [theme.theme_name]))
      } finally {
        activatingName.value = null
      }
    },
  })
}

//// Neoffice — delete a theme made on this site, with its Builder pages.
function confirmRemove(theme) {
  dialog.confirm({
    title: __('Delete {0}?', [theme.theme_name]),
    message: __('The theme and its pages in Frappe Builder are deleted for good. Shoppers do not see it: it is not live.'),
    theme: 'red',
    confirmLabel: __('Delete'),
    cancelLabel: __('Cancel'), //// Neoffice — see confirmActivate
    onConfirm: async () => {
      if (await remove(theme.name)) toast.success(__('{0} deleted', [theme.theme_name]))
    },
  })
}
</script>

<template>
  <!-- //// Neoffice — a page of the shop like the others: no back arrow nor crumbs, so it wears the shop's head. -->
  <AppPageHeader :title="__('Themes')">
    <template v-if="builderInstalled" #actions>
      <Button :label="__('New theme')" icon-left="lucide-plus" variant="solid" theme="gray" @click="creatingTheme = true" />
    </template>
  </AppPageHeader>

  <!-- //// Neoffice — neo-settings-page, neo-eyebrow, neo-card, neo-line below: the design system's sizes and cards. -->
  <PageBody class="neo-settings-page sm:!px-6">
    <div v-if="loading && !themes.length" aria-hidden="true">
      <Skeleton class="h-3.5 w-24 rounded-4" />
      <div class="mt-2 flex items-center gap-4 rounded-5 border border-outline-gray-2 px-4 py-5">
        <Skeleton class="aspect-video w-28 shrink-0 rounded-4 sm:w-44" />
        <div class="min-w-0 flex-1">
          <Skeleton class="h-4 w-32 rounded-4" />
          <Skeleton class="mt-2 h-3.5 w-56 max-w-full rounded-4" />
        </div>
      </div>
    </div>

    <EmptyState
      v-else-if="loadError"
      icon="lucide-triangle-alert"
      :title="__('Could not load themes')"
      :description="errorMessage(loadError)"
    >
      <Button :label="__('Try again')" variant="subtle" theme="gray" :loading="loading" @click="load()" />
    </EmptyState>

    <EmptyState
      v-else-if="!themes.length"
      icon="lucide-palette"
      :title="__('No themes installed')"
      :description="__('A theme ships with the app it belongs to. Install one to style the storefront.')"
    />

    <template v-else>
      <section v-if="liveTheme" data-live-theme>
        <!-- //// Neoffice — the card is the row itself. -->
        <h2 class="neo-eyebrow">{{ __('Current Theme') }}</h2>
        <ThemeRow class="neo-card neo-card--accent mt-2 !rounded-[18px]" :theme="liveTheme" featured />
      </section>

      <section v-if="libraryThemes.length" class="mt-8">
        <!-- //// Neoffice — one card per theme. -->
        <h2 class="neo-eyebrow">{{ __('Theme Library') }}</h2>
        <div class="neo-lines mt-2">
          <!-- //// Neoffice — @remove: the row's delete button. -->
          <ThemeRow
            v-for="theme in libraryThemes"
            :key="theme.name"
            class="neo-line max-sm:flex-wrap !rounded-[18px]"
            :theme="theme"
            @remove="confirmRemove"
            :activating="activatingName === theme.name"
            :disabled="Boolean(activatingName)"
            :data-library-theme="theme.name"
            @activate="confirmActivate"
          />
        </div>
      </section>
    </template>
  </PageBody>

  <NewBuilderThemeDialog v-if="builderInstalled" v-model:open="creatingTheme" />
</template>
