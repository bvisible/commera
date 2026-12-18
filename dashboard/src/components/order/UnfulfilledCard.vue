<script setup>
import { computed } from 'vue'
import { usePageQuery } from '../../utils/pageWidth'
import { Button, Dropdown } from 'frappe-ui'
import { __ } from '../../data/translation'
import FulfilmentItemRow from './FulfilmentItemRow.vue'
import PackageActionFooter from './PackageActionFooter.vue'
import SplitFooter from './SplitFooter.vue'
import SplitSelectCheckbox from './SplitSelectCheckbox.vue'
import { hasSplittableLines, sumLinesUnits, unitsLabel } from './fulfilmentView'
import { usePackageSplit } from './usePackageSplit'

/**
 * Items not yet in any package. Start packing or mark shipped at once, or enter split mode.
 */
const props = defineProps({
  currency: { type: String, default: undefined },
  lines: { type: Array, required: true },
  itemsByDetail: { type: Object, required: true },
  packages: { type: Array, default: () => [] },
  canAct: { type: Boolean, default: true },
  confirmationPending: { type: Boolean, default: false },
  busyAction: { type: String, default: null },
})

const emit = defineEmits(['mark-processing', 'fulfil-now', 'add-to-package', 'print-packing-slip'])

const isPhone = usePageQuery('(max-width: 639px)')
const buttonSize = computed(() => (isPhone.value ? 'lg' : 'sm'))
const count = computed(() => sumLinesUnits(props.lines))
// //// Neoffice — what a supplier still owes stays on the order: only the rest can be picked or packed.
// //// The split state below works on these lines, whose qty is what has arrived, so a pick, a step,
// //// "select all" and the split test can never take a unit that is still with the supplier.
const shippable = (line) => line.qty - (line.waiting || 0)
const shippableLines = computed(() => props.lines.map((line) => ({ ...line, qty: shippable(line) })))
const ready = computed(() => sumLinesUnits(shippableLines.value))
const waiting = computed(() => Math.round((count.value - ready.value) * 1e6) / 1e6)
const canSplit = computed(() => props.canAct && hasSplittableLines(shippableLines.value))
const packing = computed(() => props.packages.filter((pkg) => pkg.status === 'in_progress' && !pkg.held))

const {
  splitting,
  selectable,
  picks,
  pickList,
  picked,
  allPicked,
  somePicked,
  clearPicks,
  enterSplit,
  exitSplit,
  //// Neoffice — upstream's toggle and step are wrapped below: they work on what has arrived.
  toggle: toggleLine,
  step: stepLine,
} = usePackageSplit(
  //// Neoffice — the picks work on the lines that have arrived (shippableLines), not on all of them.
  shippableLines,
  canSplit,
  //// Neoffice — the picks start over when what has arrived changes too.
  () => props.lines.map((line) => `${line.so_detail}:${line.qty}:${line.waiting || 0}`).join(),
)

//// Neoffice — a tick takes what has arrived, the stepper stops there, and "select all" skips a line
//// with nothing of it yet (upstream's composable takes the whole quantity).
const toggle = (line) => {
  if (picks[line.so_detail] || shippable(line) > 0) toggleLine({ ...line, qty: shippable(line) })
}
//// Neoffice — the stepper stops at what has arrived.
const step = (line, change) => stepLine({ ...line, qty: shippable(line) }, change)
//// Neoffice — "select all" skips a line with nothing of it yet.
function toggleAll() {
  if (picked.value) clearPicks()
  else for (const line of shippableLines.value) if (line.qty > 0) picks[line.so_detail] = line.qty
}

//// Neoffice — units still with the supplier stay remaining even when every line that has arrived is picked.
const remaining = computed(() =>
  allPicked.value && !waiting.value ? 0 : Math.max(Math.round((count.value - picked.value) * 1e6) / 1e6, 0),
)
//// Neoffice — "all" is all that can leave today: with units still at the supplier the picks are sent as
//// they are, so the server never packs what has not arrived.
const target = () => (splitting.value && picked.value && (somePicked.value || waiting.value) ? pickList.value : null)
const markProcessing = () => emit('mark-processing', target())
const fulfilNow = () => emit('fulfil-now', target())
const addTo = (id) => emit('add-to-package', { deliveryNote: id, items: target() })

const addMenu = computed(() =>
  packing.value.map((pkg) => ({
    label: pkg.label_printed_at
      ? __('Add to Package {0} · reprint label', [pkg.no])
      : __('Add to Package {0}', [pkg.no]),
    icon: 'lucide-package-plus',
    onClick: () => addTo(pkg.id),
  })),
)

const menu = computed(() => [
  ...(canSplit.value && !splitting.value
    ? [{ label: __('Split into packages'), icon: 'lucide-split', onClick: enterSplit }]
    : []),
  { label: __('Print packing slip'), icon: 'lucide-file-text', onClick: () => emit('print-packing-slip') },
  ...(props.canAct ? addMenu.value : []),
])

const splitHint = computed(() => {
  if (!picked.value) return __('Pick the items or quantities to pack together.')
  if (allPicked.value && !waiting.value) return __('Packs all items into one package.') //// Neoffice — unless some are awaited
  return remaining.value === 1
    ? __('Packs into a new package. 1 unit stays in To ship.')
    : __('Packs into a new package. {0} units stay in To ship.', [remaining.value])
})

//// Neoffice — what a supplier still owes, said once for the whole card (each line says its own count).
const waitingHint = computed(() => {
  if (!ready.value) return __('Waiting for the supplier. Receive the goods before shipping them.')
  if (waiting.value) return __('Still with the supplier: {0}. The rest can ship.', [unitsLabel(waiting.value)])
  return ''
})
</script>

<template>
  <section
    class="rounded-5 border bg-surface-base transition-colors"
    :class="splitting ? 'border-outline-gray-4' : 'border-outline-gray-2'"
    aria-labelledby="unfulfilled-title"
  >
    <header class="flex min-h-11 items-center gap-2.5 py-2 pe-2 ps-3" :class="{ 'ps-4': !selectable }">
      <SplitSelectCheckbox
        v-if="selectable"
        :all-picked="allPicked"
        :some-picked="somePicked"
        @clear="clearPicks"
        @toggle-all="toggleAll"
      />
      <h2 id="unfulfilled-title" class="text-base font-semibold text-ink-gray-9">{{ __('To ship') }}</h2>
      <span class="text-sm tabular-nums text-ink-gray-5">{{ unitsLabel(count) }}</span>
      <span class="flex-1" />
      <Dropdown :options="menu" align="end">
        <Button
          variant="ghost"
          icon="lucide-ellipsis"
          :label="__('Items to ship actions')"
          class="max-sm:relative max-sm:before:absolute max-sm:before:-inset-1"
        />
      </Dropdown>
    </header>

    <TransitionGroup
      tag="ul"
      class="divide-y divide-outline-gray-1 border-t border-outline-gray-1"
      leave-active-class="transition duration-200 ease-in"
      leave-to-class="opacity-0"
    >
      <FulfilmentItemRow
        :currency="currency"
        v-for="line in lines"
        :key="line.so_detail"
        :item="itemsByDetail[line.so_detail]"
        :qty="line.qty"
        :selectable="selectable"
        :disabled="shippable(line) <= 0 /* //// Neoffice: nothing of it has arrived */"
        :waiting="line.waiting || 0"
        :picked="picks[line.so_detail] || 0"
        show-discounts
        @toggle="toggle(line)"
        @step="step(line, $event)"
      />
    </TransitionGroup>

    <!-- //// Neoffice — what a supplier still owes the order. -->
    <p
      v-if="waitingHint && !confirmationPending"
      class="border-t border-outline-gray-1 px-4 py-2 text-sm text-ink-gray-6"
    >
      {{ waitingHint }}
    </p>

    <footer
      v-if="canAct || confirmationPending"
      class="flex flex-col gap-3 rounded-b-5 border-t px-4 py-3 transition-colors sm:min-h-14 sm:flex-row sm:items-center sm:py-2"
      :class="
        splitting
          ? 'z-10 border-outline-gray-2 bg-surface-gray-1 max-sm:sticky max-sm:bottom-0'
          : 'border-outline-gray-1'
      "
      :aria-label="splitting ? __('Selection') : undefined"
    >
      <p v-if="confirmationPending" class="text-sm text-ink-gray-6">
        {{ __('Confirm this order before packing or shipping items.') }}
      </p>

      <SplitFooter
        v-else-if="splitting"
        :picked="picked"
        :total-units="count"
        :empty-title="__('Select items for a new package')"
        :hint="splitHint"
        :button-size="buttonSize"
        :busy="Boolean(busyAction)"
        @clear="clearPicks"
        @cancel="exitSplit"
      >
        <Dropdown v-if="picked && addMenu.length" :options="addMenu" align="end">
          <Button
            class="w-full max-sm:!text-base sm:w-auto"
            variant="outline"
            :size="buttonSize"
            icon-right="lucide-chevron-down"
            :label="__('Add to package')"
            :loading="busyAction === 'add_to_package'"
            :disabled="Boolean(busyAction && busyAction !== 'add_to_package')"
          />
        </Dropdown>
        <Button
          class="w-full max-sm:!text-base sm:w-auto"
          variant="outline"
          :size="buttonSize"
          :label="__('Ship selected')"
          :loading="busyAction === 'fulfil_items'"
          :disabled="!picked || Boolean(busyAction && busyAction !== 'fulfil_items')"
          @click="fulfilNow"
        />
        <Button
          class="w-full max-sm:!text-base sm:w-auto"
          variant="solid"
          theme="gray"
          :size="buttonSize"
          :label="__('Pack selected')"
          :loading="busyAction === 'mark_processing'"
          :disabled="!picked || Boolean(busyAction && busyAction !== 'mark_processing')"
          @click="markProcessing"
        />
      </SplitFooter>

      <PackageActionFooter
        v-else
        :can-split="canSplit"
        :split-label="__('Split into packages')"
        :button-size="buttonSize"
        :busy="Boolean(busyAction)"
        @split="enterSplit"
      >
        <Button
          class="w-full max-sm:!text-base sm:w-auto"
          variant="outline"
          :size="buttonSize"
          :label="packages.length ? __('Ship remaining items') : __('Mark as shipped')"
          :loading="busyAction === 'fulfil_items'"
          :disabled="!ready /* //// Neoffice: nothing to ship yet */ || Boolean(busyAction && busyAction !== 'fulfil_items')"
          @click="fulfilNow"
        />
        <Button
          class="w-full max-sm:!text-base sm:w-auto"
          variant="solid"
          theme="gray"
          :size="buttonSize"
          :label="__('Start packing')"
          :loading="busyAction === 'mark_processing'"
          :disabled="!ready /* //// Neoffice: nothing to pack yet */ || Boolean(busyAction && busyAction !== 'mark_processing')"
          @click="markProcessing"
        />
      </PackageActionFooter>
    </footer>
  </section>
</template>
