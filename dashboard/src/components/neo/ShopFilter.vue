<!-- //// Neoffice — added file (no upstream equivalent).
     « Shop: all ▾ », the list's narrowing to one shop (design board 05). The shops are the ones of Settings → Shops. -->
<script setup>
import { computed } from 'vue'
import { Button, Dropdown } from 'frappe-ui'
import { shopsPage } from '../../data/shops'
import { __ } from '../../data/translation'

// '' is every shop.
const shop = defineModel({ type: String, required: true })

const shops = computed(() => shopsPage.value?.shops ?? [])
const titleOf = (name) => shops.value.find((row) => row.name === name)?.title ?? name
// The name alone once chosen: with « Shop: » before it the list's bar took a second line.
const label = computed(() => (shop.value ? titleOf(shop.value) : __('Shop: all')))
const options = computed(() =>
  [{ name: '', title: __('All the shops') }, ...shops.value].map((row) => ({
    label: row.title,
    icon: row.name === shop.value ? 'lucide-check' : null,
    onClick: () => (shop.value = row.name),
  })),
)
</script>

<template>
  <Dropdown :options="options" align="end">
    <Button class="max-w-44" :label="label" :title="shop ? __('Shop: {0}', [label]) : undefined" icon-right="lucide-chevron-down" />
  </Dropdown>
</template>
