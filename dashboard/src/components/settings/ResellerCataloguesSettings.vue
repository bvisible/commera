<!-- //// Neoffice — added file (no upstream equivalent).
     Settings → Wholesale: the catalogues the resellers make. The right itself is given in the window of a group. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Switch, toast } from 'frappe-ui'
import { useAdminAction, useAdminRead } from '../../data/api'
import { count, longDate } from '../../data/format'
import { __ } from '../../data/translation'
import { customerRoute } from '../../ia/routes'

const CUT_SHOWN = 3

const props = defineProps({ groups: { type: Array, required: true } })
const emit = defineEmits(['open-group'])

const router = useRouter()
const request = useAdminRead('reseller_catalogues.get_reseller_catalogue_settings', { quiet: true })
const page = ref(null)
watch(() => request.data, (data) => data && (page.value = data))
// The box of a group is ticked in its window, which this page reads again when it closes.
watch(() => props.groups, () => page.value && request.reload())

const save = useAdminAction('reseller_catalogues.save_reseller_catalogue_settings')
async function toggle(enabled) {
  try {
    const answer = await save.submit({ enabled: enabled ? 1 : 0 })
    if (!answer) return
    page.value = answer
    toast.success(__('Saved'))
  } catch {
    // useAdminAction has already said why.
  }
}

const customers = (number) => (number === 1 ? __('1 customer') : __('{0} customers', [count(number)]))
const cut = computed(() => page.value.cut.slice(0, CUT_SHOWN))
const others = computed(() => page.value.cut.length - cut.value.length)

const activity = computed(() => {
  const { resellers, catalogues, links, feeds_read: feeds } = page.value
  if (!catalogues && !feeds) return __('No catalogue made')
  return [
    resellers === 1 ? __('1 reseller') : __('{0} resellers', [count(resellers)]),
    catalogues === 1 ? __('1 catalogue') : __('{0} catalogues', [count(catalogues)]),
    links === 1 ? __('1 link') : __('{0} links', [count(links)]),
    feeds === 1 ? __('1 feed read') : __('{0} feeds read', [count(feeds)]),
  ].join(', ')
})
</script>

<template>
  <section v-if="page" class="neo-card">
    <h3 class="neo-card__title">{{ __("Resellers' catalogues") }}</h3>
    <label class="neo-row">
      <span class="min-w-0 flex-1">
        <span class="neo-line__name block">{{ __('Resellers make their catalogues') }}</span>
        <span class="neo-line__meta block">{{ __('With their brand and their selling prices. The right is given in the window of a group.') }}</span>
      </span>
      <Switch
        size="sm"
        :aria-label="__('Resellers make their catalogues')"
        :model-value="page.enabled"
        :disabled="save.loading"
        @update:model-value="toggle"
      />
    </label>
    <div v-for="row in page.groups" :key="row.group" class="neo-row">
      <span class="min-w-0 flex-1">
        <span class="neo-line__name block">{{ __('Open to', null, 'The groups that make catalogues') }}</span>
        <span class="neo-line__meta block">{{ row.group }}, {{ customers(row.customers) }}</span>
      </span>
      <button type="button" class="neo-textlink" @click="emit('open-group', row.group)">{{ __('Open the group') }} →</button>
    </div>
    <div v-if="page.given || !page.groups.length" class="neo-row">
      <span class="min-w-0 flex-1">
        <span class="neo-line__name block">{{ page.given ? __('Given to one customer alone') : __('Open to nobody') }}</span>
        <span class="neo-line__meta block">{{ page.given ? customers(page.given) : __('No group has them yet.') }}</span>
      </span>
    </div>
    <div v-for="row in cut" :key="row.customer" class="neo-row">
      <span class="min-w-0 flex-1">
        <span class="neo-line__name block">{{ __('Cut off alone') }}</span>
        <span class="neo-line__meta block">{{ __('{0}, on {1}', [row.title, longDate(row.decided_on)]) }}</span>
      </span>
      <button type="button" class="neo-textlink" @click="router.push(customerRoute(row.customer))">{{ __('Their page') }} →</button>
    </div>
    <p v-if="others > 0" class="neo-help m-0 pb-2">{{ others === 1 ? __('And 1 other.') : __('And {0} others.', [count(others)]) }}</p>
    <div class="neo-row">
      <span class="min-w-0 flex-1">
        <span class="neo-line__name block">{{ __('Over 30 days') }}</span>
        <span class="neo-line__meta block">{{ activity }}</span>
      </span>
    </div>
  </section>
</template>
