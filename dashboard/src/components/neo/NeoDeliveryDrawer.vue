<!-- //// Neoffice — added file (no upstream equivalent).
     A delivery option in the window at the right: offered or not, where and to whom (saved as ticked), then its own fields
     (upstream's editor, saved by its button). Closing with fields typed and not saved asks first. -->
<script setup>
import { computed, ref, watch } from 'vue'
import NeoCollection from './NeoCollection.vue'
import NeoDrawer from './NeoDrawer.vue'
import NeoRulesFields from './NeoRulesFields.vue'
import DeliveryOptionConfig from '../settings/DeliveryOptionConfig.vue'
import { createAdminCaller } from '../../data/adminCaller'
import { __ } from '../../data/translation'
import { confirmLeave } from '../../utils/confirmLeave'

const props = defineProps({
  // Null while creating.
  option: { type: Object, default: null },
  store: { type: Object, required: true },
})

const emit = defineEmits(['created'])
const open = defineModel('open', { type: Boolean, required: true })

const { call } = createAdminCaller('delivery_options.')
const rules = ref(null)
const isDirty = ref(false)
const state = ref('')

watch(
  () => [open.value, props.option?.name],
  async () => {
    rules.value = null
    isDirty.value = false
    state.value = ''
    if (!open.value || !props.option) return
    rules.value = await call('get_delivery_option_rules', { name: props.option.name })
  },
  { immediate: true },
)

async function saveRules(changes) {
  state.value = 'saving'
  const data = await call('save_delivery_option_rules', { name: props.option.name, rules: changes })
  if (data) rules.value = data
  state.value = data ? 'saved' : ''
  if (data) await props.store.load()
}

async function submit(values) {
  const saved = await props.store.mutate('save_delivery_option', { name: props.option?.name ?? '', values })
  if (saved) isDirty.value = false
  return saved
}

// A switch of the editor fires neither input nor change.
function onClick(event) {
  if (event.target.closest('[role="switch"]')) isDirty.value = true
}

function onSaved(name) {
  if (!props.option) emit('created', name)
}

async function beforeClose() {
  if (!isDirty.value) return true
  const leave = await confirmLeave(__('Discard changes?'), __('What you entered here is not saved.'), __('Discard'))
  if (leave) isDirty.value = false
  return leave
}

const whoSees = computed(() => {
  if (!rules.value) return ''
  if (props.option?.collected_at) return __('Collected in store: {0}', [props.option.collected_at])
  const shops = rules.value.shops.length ? __('in {0}', [rules.value.shops.join(', ')]) : __('in every shop')
  return rules.value.customer_groups.length
    ? __('Only a signed-in customer of {0} sees it, {1}.', [rules.value.customer_groups.join(', '), shops])
    : __('Every buyer sees it, {0}.', [shops])
})
</script>

<template>
  <NeoDrawer
    v-model:open="open"
    :eyebrow="option ? __('Configure') : __('New')"
    :title="option ? option.title : __('Add a service')"
    :before-close="beforeClose"
  >
    <NeoCollection
      v-if="option"
      :option="option"
      :disabled="store.readOnly.value"
      :reload="store.load"
      @saving="state = 'saving'"
      @saved="(isSaved) => (state = isSaved ? 'saved' : '')"
    />
    <template v-if="option && rules && !option.collected_at">
      <NeoRulesFields :options="rules.options" :shops="rules.shops" :groups="rules.customer_groups" :disabled="store.readOnly.value" @change="saveRules" />
      <p class="neo-help mt-3">{{ __('Nothing ticked: everywhere, for everyone.') }}</p>
    </template>

    <!-- neo-settings-page: the window's own side gutters replace the old dialog's. -->
    <div v-if="!store.readOnly.value && !option?.collected_at" class="neo-settings-page mt-6" @input="isDirty = true" @change="isDirty = true" @click="onClick">
      <DeliveryOptionConfig
        :key="option?.name ?? 'new'"
        :option="option"
        :provider="option?.provider ?? store.offlineProvider.value"
        :providers="store.providers.value"
        :offline-provider="store.offlineProvider.value"
        :currency="store.currency.value"
        :submit="submit"
        @back="beforeClose().then((ok) => ok && (open = false))"
        @saved="onSaved"
      />
    </div>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('What the buyer sees') }}</p>
      <div class="rounded-lg border border-outline-gray-2 bg-surface-base p-3">
        <p class="m-0 flex items-center gap-2 text-base-medium">
          <span class="size-4 shrink-0 rounded-full border-[5px] border-ink-gray-9" aria-hidden="true" />
          {{ option?.collected_at || option?.title || __('Standard delivery') }}
        </p>
        <!-- Collected in store, the buyer chooses the place: the option's own words are read nowhere. -->
        <template v-if="!option?.collected_at">
          <p v-if="option?.delivery_time" class="neo-help mt-2">{{ option.delivery_time }}</p>
          <p v-if="option?.description" class="neo-help mt-2">{{ option.description }}</p>
        </template>
      </div>
      <p v-if="whoSees" class="neo-note mt-3">{{ whoSees }}</p>
      <p v-if="state" class="mt-auto pt-3" aria-live="polite">
        <span class="neo-pill" :class="state === 'saved' ? 'neo-pill--success' : 'neo-pill--muted'">
          {{ state === 'saved' ? __('Saved') : __('Saving…') }}
        </span>
      </p>
    </template>
  </NeoDrawer>
</template>
