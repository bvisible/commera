<!-- //// Neoffice — added file (no upstream equivalent). « Print » in the head of a parcel (design board 12/m3): the packing slip
     and the return sheet of a shop that slips one into each parcel. Another shop keeps « Print packing slip » in the menu. -->
<script setup>
import { computed } from 'vue'
import { Button, Dropdown } from 'frappe-ui'
import { __ } from '../../data/translation'
import { papersOf } from './parcelPapers'
import { useParcelPapers } from './returnSheet'

const props = defineProps({ pkg: { type: Object, required: true } })
const papers = useParcelPapers()

const options = computed(() =>
  papersOf(props.pkg.lines?.length ?? 0).map((choice) => ({ label: choice.label, pages: choice.pages, onClick: () => papers.print(props.pkg.id, choice.papers) })),
)
</script>

<template>
  <Dropdown v-if="papers?.isOn()" :options="options" align="end">
    <Button :label="__('Print')" variant="subtle" theme="gray" icon-left="lucide-printer" icon-right="lucide-chevron-down" :loading="papers.isBusy()" data-print-papers />
    <template #item-suffix="{ item }">
      <span class="ps-6 text-sm tabular-nums text-ink-gray-5">{{ item.pages }}</span>
    </template>
  </Dropdown>
</template>
