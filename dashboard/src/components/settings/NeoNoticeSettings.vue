<!-- //// Neoffice — added file (no upstream equivalent). Where the shop reads its own notices: the addresses the merchant
     chose, never everybody who holds a role (commera/shop_notices.py). -->
<script setup>
import { computed, ref, watch } from 'vue'
import { SettingsRow, Textarea, toast } from 'frappe-ui'
import { trySubmit, useAdminAction, useAdminRead } from '../../data/api'
import { __ } from '../../data/translation'

const props = defineProps({
  active: { type: Boolean, default: false },
})

const read = useAdminRead('shop_notices.get_shop_notices', { immediate: false })
const save = useAdminAction('shop_notices.save_shop_notices')
const saved = ref(null)
// What is typed stays the merchant's until it is saved: a refused address leaves the others there.
const typed = ref('')

watch(
  () => props.active,
  (isActive) => isActive && !read.loading && read.reload(),
  { immediate: true },
)
watch(() => read.data, show, { immediate: true })

function show(answer) {
  if (!answer) return
  saved.value = answer
  typed.value = answer.addresses
}

const hint = computed(() =>
  saved.value?.contact_address
    ? __('Several addresses: separate them with a comma. Left empty, they go to {0}, the address of your contact form.', [saved.value.contact_address])
    : __('Several addresses: separate them with a comma. Left empty, no email leaves: only the bell tells the people who run the shop.'),
)

async function store() {
  if (typed.value.trim() === saved.value.addresses) return
  if (!(await trySubmit(save, { addresses: typed.value }))) return
  show(save.data)
  toast.success(__('Saved'))
}
</script>

<template>
  <section v-if="saved" class="border-b border-outline-gray-1 pb-3">
    <h3 class="text-base font-medium text-ink-gray-8">{{ __('Notices to your shop') }}</h3>
    <p class="mt-1 text-p-sm text-ink-gray-6">
      {{ __('A quote asked for, a payment that has no order or came too late, money your payment provider sent back.') }}
    </p>
    <SettingsRow :title="__('Sent to', null, 'Notices to your shop')" :description="hint">
      <Textarea
        v-model="typed"
        class="w-full sm:w-72"
        :rows="3"
        inputmode="email"
        autocapitalize="off"
        spellcheck="false"
        :aria-label="__('Sent to', null, 'Notices to your shop')"
        :placeholder="saved.contact_address ?? ''"
        :disabled="save.loading"
        @change="store"
      />
    </SettingsRow>
  </section>
</template>
