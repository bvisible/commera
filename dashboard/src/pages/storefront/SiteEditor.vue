<!-- //// Neoffice — added file (no upstream equivalent): the shop's door to the site editor, the Builder's bundle
     //// (builder/public/site_editor/site-editor.js), mounted as Builder mounts it. -->
<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppPageHeader from '../../components/AppPageHeader.vue'
import { useMethodRead } from '../../data/api'
import { __ } from '../../data/translation'
import { useIsMobile } from '../../utils/useIsMobile'

const route = useRoute()
const router = useRouter()
const isMobile = useIsMobile()
const host = ref()
const failed = ref(false)
let editor
let gone = false
const bootRequest = useMethodRead('builder.site_editor.api.boot', { immediate: false, quiet: true })

const segments = () => [route.params.path ?? []].flat()
const navigate = (path, { replace = false } = {}) => {
  const to = { name: 'StorefrontSiteEditor', params: { path } }
  return replace ? router.replace(to) : router.push(to)
}

const loadBundle = (src) =>
  new Promise((resolve, reject) => {
    if (window.NeoSiteEditor) return resolve()
    const script = document.createElement('script')
    script.src = src
    script.onload = () => resolve()
    script.onerror = () => {
      script.remove()
      reject(new Error(src))
    }
    document.head.appendChild(script)
  })

onMounted(async () => {
  try {
    const boot = await bootRequest.submit()
    if (!boot?.asset_url) throw new Error('the site editor is not built on this server')
    await loadBundle(boot.asset_url)
    if (gone || !host.value) return
    editor = window.NeoSiteEditor.mount(host.value, { path: segments(), navigate, boot })
  } catch (error) {
    console.error('[site editor]', error)
    failed.value = true
  }
})

watch(
  () => route.params.path,
  () => route.name === 'StorefrontSiteEditor' && editor?.update(segments()),
)

onBeforeUnmount(() => {
  gone = true
  editor?.unmount()
})
</script>

<template>
  <!-- The editor draws its own head; the phone keeps the shop's header, for its menu button. -->
  <AppPageHeader v-if="isMobile" :title="__('Site')" />
  <div ref="host" />
  <p v-if="failed" class="p-5 text-base text-ink-gray-6">
    {{ __('The site editor could not open. Reload the page.') }}
  </p>
</template>
