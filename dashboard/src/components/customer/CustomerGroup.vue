<!-- //// Neoffice — added file (no upstream equivalent) -->
<script setup>
// The customer's group, which a payment method may be reserved to. Who may not write the customer only reads it.
import { computed } from 'vue'
import { Select, toast } from 'frappe-ui'
import { useAdminAction } from '../../data/api'
import { __ } from '../../data/translation'

const props = defineProps({
  customer: { type: Object, required: true },
})
const emit = defineEmits(['saved'])

const action = useAdminAction('customers.save_customer_group')
const options = computed(() => {
  const current = props.customer.customer_group
  const groups = props.customer.customer_groups ?? []
  // A customer may sit on a folder of groups, which is not offered again: it stays shown as it is.
  const names = current && !groups.includes(current) ? [current, ...groups] : groups
  return names.map((name) => ({ label: name, value: name }))
})

async function choose(group) {
  if (group === props.customer.customer_group) return
  try {
    if (await action.submit({ customer: props.customer.id, customer_group: group })) {
      emit('saved', group)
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
    :model-value="customer.customer_group"
    :options="options"
    :disabled="action.loading"
    @update:model-value="choose"
  />
  <p v-else class="text-p-base text-ink-gray-7">{{ customer.customer_group }}</p>
</template>
