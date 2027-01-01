<script setup>
import { Button } from 'frappe-ui'
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import EmptyState from '../components/EmptyState.vue'
import { canBuildCustomPlugins } from '../data/boot'
import { __ } from '../data/translation'
import { pluginNavItems } from '../ia/plugins' //// Neoffice
import { openSettings } from '../ia/settingsRoute'

//// Neoffice — a plugin that opens a window has a row in the menu and no page, so an account that holds only such plugins
//// lands here: it is told to pick one, not that it has nothing.
const hasPlugins = pluginNavItems().length > 0
</script>

<template>
  <!-- //// Neoffice — the page wears the name of the application's tile, never the product's. -->
  <AppPageHeader :title="__('Online Shop')" />

  <PageBody>
    <!-- //// Neoffice — see hasPlugins; upstream's own message is the other case. -->
    <EmptyState v-if="hasPlugins" icon="lucide-blocks" :title="__('Choose a plugin in the menu')" />
    <EmptyState
      v-else
      icon="lucide-lock"
      :title="__('No pages are available to you yet')"
      :description="
        canBuildCustomPlugins
          ? __('Add a custom plugin in plugin settings, or ask your store admin to give you access to a plugin.')
          : __('Ask your store admin to give you access to a plugin or the store dashboard.')
      "
    >
      <template v-if="canBuildCustomPlugins" #actions>
        <Button :label="__('Open plugin settings')" icon-left="lucide-blocks" @click="openSettings('plugins')" />
      </template>
    </EmptyState>
  </PageBody>
</template>
