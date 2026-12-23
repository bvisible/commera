<!-- //// Neoffice — added file (no upstream equivalent).
     The search engines in Settings → Analytics & pixels (design board 36): telling them of a change, and the sitemap. -->
<script setup>
import { ref, watch } from 'vue'
import { Button, Switch, toast } from 'frappe-ui'
import { trySubmit, useAdminAction, useAdminRead } from '../../data/api'
import { __ } from '../../data/translation'

const props = defineProps({ active: { type: Boolean, default: false } })

const engines = useAdminRead('search_engines.get_search_engines', { immediate: false, quiet: true })
const save = useAdminAction('search_engines.save_search_engines')
watch(() => props.active, (isActive) => isActive && engines.reload(), { immediate: true })

const isOn = ref(false)
watch(() => engines.data, (data) => data && (isOn.value = data.on), { immediate: true })

async function toggle(on) {
  isOn.value = on
  if (!(await trySubmit(save, { on: on ? 1 : 0 }))) return (isOn.value = !on)
  toast.success(on ? __('Search engines are told of your changes') : __('Search engines are no longer told'))
}

const withoutProtocol = (address) => address.replace(/^https?:\/\//, '')
</script>

<template>
  <section v-if="engines.data" class="pt-5">
    <p class="text-sm text-ink-gray-5">{{ __('Search engines') }}</p>
    <label class="neo-set__row">
      <span class="neo-set__text">
        <span class="text-base-medium leading-tighter text-ink-gray-8">{{ __('Tell the search engines') }}</span>
        <span class="text-base leading-5 text-ink-gray-6">{{ __('A new, changed or removed product is announced right away to Bing and the engines that follow IndexNow. Google reads your sitemap.') }}</span>
      </span>
      <Switch size="sm" :aria-label="__('Tell the search engines')" :model-value="isOn" :disabled="save.loading" @update:model-value="toggle" />
    </label>
    <div v-for="row in engines.data.sitemaps" :key="row.address" class="neo-set__row">
      <span class="neo-set__text">
        <span class="text-base-medium leading-tighter text-ink-gray-8">{{ row.shop ? __('Sitemap of {0}', [row.shop]) : __('Sitemap') }}</span>
        <span class="text-base leading-5 text-ink-gray-6 break-all">{{ withoutProtocol(row.address) }}</span>
      </span>
      <Button variant="outline" size="md" :label="__('Open', null, 'Button')" icon-right="lucide-external-link" :href="row.address" />
    </div>
  </section>
</template>
