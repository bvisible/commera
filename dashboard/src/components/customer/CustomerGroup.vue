<!-- //// Neoffice — added file (no upstream equivalent) -->
<script setup>
// The customer's group, which a payment method may be reserved to. Who may not write the customer only reads it.
import { computed, ref, watch } from 'vue'
import { Select, toast } from 'frappe-ui'
import { useAdminAction } from '../../data/api'
import { __ } from '../../data/translation'

const props = defineProps({
  customer: { type: Object, required: true },
})
const emit = defineEmits(['saved'])

const action = useAdminAction('customers.save_customer_group')
// The page's record is not deeply reactive: the list keeps its own copy of what it shows.
const group = ref(props.customer.customer_group)
watch(
  () => props.customer.customer_group,
  (value) => (group.value = value),
)
const options = computed(() => {
  const current = group.value
  const groups = props.customer.customer_groups ?? []
  // A customer may sit on a folder of groups, which is not offered again: it stays shown as it is.
  const names = current && !groups.includes(current) ? [current, ...groups] : groups
  return names.map((name) => ({ label: name, value: name }))
})

async function choose(chosen) {
  if (chosen === group.value) return
  try {
    if (await action.submit({ customer: props.customer.id, customer_group: chosen })) {
      group.value = chosen
      emit('saved', chosen)
      toast.success(__('{0} saved', [__('Customer Group')]))
    }
  } catch {
    // useAdminAction has already said why.
  }
}
</script>

<template>
  <Select
    v-if="customer.customer_groups"
    class="w-full max-sm:h-10"
    :aria-label="__('Customer Group')"
    :model-value="group"
    :options="options"
    :disabled="action.loading"
    @update:model-value="choose"
  />
  <p v-else class="text-p-base text-ink-gray-7">{{ group }}</p>
</template>
