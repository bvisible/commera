<!-- //// Neoffice — added file (no upstream equivalent): a product made from a Website Item says where it is set, so a seller
     does not edit here what the Website Item takes back. -->
<script setup>
import { Alert } from 'frappe-ui'
import { erpnextLink } from '../../data/erpnext'
import { __ } from '../../data/translation'

const props = defineProps({
  websiteItem: { type: String, default: null },
})

const openAction = {
  label: __('Open the Website Item'),
  variant: 'subtle',
  theme: 'gray',
  onClick: () => window.open(erpnextLink('Website Item', props.websiteItem), '_blank', 'noopener'),
}
</script>

<template>
  <Alert
    v-if="websiteItem"
    theme="blue"
    :title="__('This product follows its Website Item')"
    :description="__('Its name, photos, texts, address and whether it is online are set on the Website Item. What you change here is replaced when that one changes.')"
    :primary-action="openAction"
  />
</template>
