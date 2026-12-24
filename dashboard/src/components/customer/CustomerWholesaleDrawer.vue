<!-- //// Neoffice — added file (no upstream equivalent).
     The customer's group and price list, and the access itself when they have none. Nothing is written before the button. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { Button, Select, toast } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import { useAdminAction } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { __ } from '../../data/translation'
import { askConfirm } from '../../utils/confirmDialog'

// reka's Select refuses an empty value.
const NONE = '__none__'

const props = defineProps({
  customer: { type: Object, required: true },
  account: { type: Object, required: true },
  // The list they buy at today, none while they pay the public price.
  prices: { type: String, default: undefined },
})
const emit = defineEmits(['saved'])
const open = defineModel('open', { type: Boolean, required: true })

const isNew = props.account.b2b_status !== 'Approved'
const initial = { group: props.customer.customer_group ?? '', price_list: props.account.price_list || NONE }
const form = reactive({ ...initial })
const isDirty = computed(() => form.group !== initial.group || form.price_list !== initial.price_list)

const saveGroup = useAdminAction('customers.save_customer_group', { quiet: true })
const saveAccess = useAdminAction('b2b.save_customer_b2b', { quiet: true })
const isSaving = ref(false)
const refusal = ref('')
watch(form, () => (refusal.value = ''))

// A customer may sit on a folder of groups, which is not offered again: it stays shown as it is.
const groups = computed(() => {
  const names = props.customer.customer_groups ?? []
  return (names.includes(initial.group) ? names : [initial.group, ...names]).map((name) => ({ label: name, value: name }))
})
const fallback = computed(() => props.account.default_price_list)
const lists = computed(() => [
  { label: __('None of their own'), value: NONE },
  ...(props.account.price_list_options ?? []).map((name) => ({ label: name, value: name })),
])
const listNote = computed(() => {
  if (form.price_list !== NONE) return __("It comes before their group's and the default one.")
  if (fallback.value) return __("Their group's list, or the default one: {0}.", [fallback.value])
  return __("Their group's list. The shop has no default one.")
})

async function beforeClose() {
  if (!isDirty.value) return true
  return askConfirm({
    title: __('Discard changes?'),
    message: __('What you changed on this customer is not saved.'),
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
}
async function cancel() {
  if (await beforeClose()) open.value = false
}

async function submit() {
  if (isSaving.value) return
  refusal.value = ''
  isSaving.value = true
  const regrouped = form.group !== initial.group
  try {
    if (regrouped && !(await saveGroup.submit({ customer: props.customer.id, customer_group: form.group }))) return
    const values = { customer: props.customer.id }
    // The desk writes this list too: one nobody touched here is not sent, or it would undo what the desk has just changed.
    if (form.price_list !== initial.price_list) values.price_list = form.price_list === NONE ? '' : form.price_list
    if (await saveAccess.submit(isNew ? { ...values, b2b_status: 'Approved' } : values)) {
      emit('saved', regrouped ? form.group : undefined)
      toast.success(isNew ? __('Wholesale access given') : __('Saved'))
      open.value = false
    }
  } catch (error) {
    // Said beside the button, where it stays until something is changed; what was chosen stays too.
    refusal.value = errorMessage(error)
  } finally {
    isSaving.value = false
  }
}
</script>

<template>
  <NeoDrawer
    v-model:open="open"
    :eyebrow="__('Wholesale · {0}', [customer.name])"
    :title="isNew ? __('Give wholesale access') : __('Change what they get')"
    :before-close="beforeClose"
  >
    <form id="customer-wholesale" class="flex flex-col gap-5" @submit.prevent="submit">
      <div v-if="customer.customer_groups">
        <label class="neo-help mb-1 block">{{ __('Customer Group') }}</label>
        <Select v-model="form.group" class="w-full" :options="groups" />
        <p class="neo-help mb-0 mt-1">{{ __('It decides their prices, their payments and their deliveries.') }}</p>
      </div>
      <div>
        <label class="neo-help mb-1 block">{{ __('A price list of their own') }}</label>
        <Select v-model="form.price_list" class="w-full" :options="lists" />
        <p class="neo-help mb-0 mt-1">{{ listNote }}</p>
      </div>
    </form>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('This customer') }}</p>
      <p class="neo-rail__title break-words" dir="auto">{{ customer.name }}</p>
      <p v-if="customer.city" class="neo-line__meta m-0">{{ customer.city }}</p>
      <dl class="neo-facts mt-3">
        <div class="neo-facts__row">
          <dt>{{ __('Pays today') }}</dt>
          <dd><strong>{{ prices ?? __('Public price') }}</strong></dd>
        </div>
      </dl>
      <div class="mt-auto flex flex-col gap-2 pt-4">
        <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
        <Button
          variant="solid"
          theme="gray"
          size="md"
          type="submit"
          form="customer-wholesale"
          :loading="isSaving"
          :disabled="!isNew && !isDirty"
          :label="isNew ? __('Give access') : __('Save')"
        >
          <template #suffix><kbd class="neo-key">↵</kbd></template>
        </Button>
        <Button variant="outline" size="md" :label="__('Cancel')" @click="cancel">
          <template #suffix><kbd class="neo-key">Esc</kbd></template>
        </Button>
      </div>
    </template>
  </NeoDrawer>
</template>
