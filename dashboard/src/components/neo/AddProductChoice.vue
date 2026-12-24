<!-- //// Neoffice — added file (no upstream equivalent). « Add product » first asks: an item of Neoffice, or a new product?
     Items are ticked in the import's list; one leads to its page, several to a summary of what each still needs. -->
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Alert, Button, Progress, Spinner, toast } from 'frappe-ui'
import { DialogDescription } from 'reka-ui'
import { addedBody, addedTitle, itemsLeftLabel, putOnlineLabel, soleProduct, stateOf, takeLabel } from '../../data/addedProducts'
import { resumeErpnextPolling } from '../../data/erpnextImport'
import { runPercent } from '../../data/erpnextImportState'
import { exactMoney as money } from '../../data/format'
import { publishedBody } from '../../data/importCounts'
import { imp, importsLanded, publishImportAction } from '../../data/importFlow'
import { MAX_PRODUCT_OPTIONS } from '../../data/optionSizes'
import { isStorefrontPublished } from '../../data/storefront'
import { trySubmit } from '../../data/api'
import { addedRequest, adding, backToList, beginChoice, closeTakeItems, itemsLeft, noteUnseenEnd, openNewProduct, openSheetImport, openTakeItems, takeTicked } from '../../data/takeItems'
import { __ } from '../../data/translation'
import { productRoute } from '../../ia/routes'
import DialogShell from '../DialogShell.vue'
import DotList from '../DotList.vue'
import Thumb from '../Thumb.vue'
import ImportResult from '../import/ImportResult.vue'
import ImportRowList from '../import/ImportRowList.vue'
import ErpnextPickStep from '../import/steps/ErpnextPickStep.vue'

const router = useRouter()
const body = ref(null)
const shell = ref(null)

const view = computed(() => adding.view)
const ticked = computed(() => imp.erpnext.selected.length)
const status = computed(() => imp.erpnext.status)
const published = computed(() => imp.erpnext.published?.published ?? null)
const products = ref([])
const readyProducts = computed(() => products.value.filter((product) => product.is_ready))
const ready = computed(() => readyProducts.value.length)
const isSettled = computed(() => imp.phase === 'done' || imp.phase === 'failed')

watch(view, async (now, before) => {
  if (now === 'choice') beginChoice()
  if (now === 'run' && imp.phase === 'done') loadAdded()
  if (!now || !before) return
  // The body changes under the button that was pressed: the new heading takes the focus, and the list starts at its top.
  shell.value?.scrollToTop()
  focusHeading()
})

async function focusHeading() {
  await nextTick()
  const heading = body.value?.querySelector('h2')
  if (!heading) return
  heading.tabIndex = -1
  heading.focus({ preventScroll: true })
}

async function loadAdded() {
  products.value = []
  if (!imp.erpnext.log || !status.value?.created) return
  const data = await addedRequest.fetch()
  if (data) products.value = data
}

const isOwnRun = computed(() => imp.source === 'erpnext' && !imp.open)
watch(
  () => imp.phase,
  async (phase) => {
    if (!['done', 'failed'].includes(phase) || !isOwnRun.value) return
    // Closed while it ran: said in a word, and the summary waits for the next opening.
    if (!view.value) {
      noteUnseenEnd()
      if (status.value?.created) importsLanded.value += 1
      if (phase === 'failed') toast.error(failedTitle.value)
      else toast.success(addedTitle(status.value?.created ?? 0, null))
      return
    }
    if (phase === 'failed') return
    const sole = soleProduct(status.value, imp.erpnext.selected)
    if (sole) return openProduct(sole)
    await loadAdded()
    focusHeading()
  },
)

function openProduct(itemCode) {
  closeTakeItems()
  router.push(`${productRoute(itemCode)}?from=neoffice`)
}

// Only the products that are ready: the import's own « Publish all » would also put online the priced colour of a product
// this window says has no price.
async function putOnline() {
  if (publishImportAction.loading) return
  const templates = readyProducts.value.map((product) => product.item_template)
  if (!(await trySubmit(publishImportAction, { item_templates: templates }))) return
  imp.erpnext.published = publishImportAction.data
  await loadAdded()
  focusHeading()
}

function viewProducts() {
  closeTakeItems()
  router.push('/products')
}

function close() {
  if (imp.phase === 'running' && view.value === 'run') toast.info(__('The products are still being added. Open « Add product » again to see them.'))
  closeTakeItems()
}

const cards = computed(() => [
  {
    icon: 'lucide-package-check',
    title: __('Take an item from Neoffice'),
    body: __('It is already among your items. Tick one, or several.'),
    note: itemsLeft.value ? (itemsLeft.value.total ? itemsLeftLabel(itemsLeft.value.total) : __('All your items are in the shop already.')) : ' ',
    disabled: Boolean(itemsLeft.value) && !itemsLeft.value.total && !itemsLeft.value.skipped,
    run: openTakeItems,
  },
  {
    icon: 'lucide-plus',
    title: __('Create a new product'),
    body: __('It exists nowhere yet. Its item is created in Neoffice at the same time.'),
    note: __('Title, price, photos'),
    run: openNewProduct,
  },
])

const pickBlocker = computed(() => {
  if (!imp.erpnext.selectionReady) return __('Loading your items…')
  return ticked.value ? '' : __('Tick at least one item.')
})

const factsOf = (product) =>
  [
    product.price != null && { label: money(product.price), class: 'tabular-nums' },
    { label: __('{0} in stock', [product.stock]), class: 'tabular-nums' },
    !product.image && __('no photo'),
  ].filter(Boolean)

const nameOf = (row) => ({ key: row.item_code, name: row.item_name || row.item_code })
const failures = computed(() => (status.value?.failed ?? []).map((row) => ({ ...nameOf(row), message: row.error })))
const folded = computed(() =>
  (status.value?.folded ?? []).map((row) => ({
    ...nameOf(row),
    message: __('Its {0} are kept in the label of its third option, and its options cannot be edited.', [row.options.join(', ')]),
  })),
)

const summary = computed(() => {
  if (published.value != null) {
    const left = imp.erpnext.published.not_published.length
    return (!left && addedBody(products.value)) || publishedBody(published.value, left, isStorefrontPublished.value)
  }
  if (status.value?.created) return addedBody(products.value)
  if (status.value?.skipped) return __('What you ticked is in the shop already.')
  return ''
})
const failedTitle = computed(() => (imp.erpnext.startFailed ? __('No product was added') : __('Not every product was added')))
</script>

<template>
  <DialogShell
    ref="shell"
    :open="Boolean(view)"
    :title="__('Add product')"
    size="5xl"
    position="top"
    :dismissible="view === 'choice'"
    close-button="always"
    @update:open="(open) => (open ? null : close())"
  >
    <template v-if="view === 'pick'" #header>
      <DialogDescription class="mt-1 text-p-sm text-ink-gray-6">{{ __('Take an item from Neoffice') }}</DialogDescription>
    </template>

    <div ref="body" class="sm:pt-2">
      <div v-if="view === 'choice'" class="space-y-6">
        <div>
          <h2 class="text-lg-semibold text-ink-gray-9">{{ __('Where does this product come from?') }}</h2>
          <p class="mt-1.5 text-p-base text-ink-gray-6">{{ __('An item you already have keeps its price and its stock.') }}</p>
        </div>
        <div class="grid gap-4 sm:grid-cols-2">
          <button
            v-for="card in cards"
            :key="card.icon"
            type="button"
            class="flex flex-col rounded-5 border border-outline-gray-1 p-5 text-start transition enabled:hover:bg-surface-gray-1 disabled:cursor-default disabled:opacity-60"
            :disabled="card.disabled"
            @click="card.run"
          >
            <span class="flex w-full items-start gap-3">
              <span :class="[card.icon, 'size-5 shrink-0 text-ink-gray-7']" aria-hidden="true" />
              <span class="min-w-0 flex-1">
                <span class="block text-base-semibold text-ink-gray-8">{{ card.title }}</span>
                <span class="mt-1 block text-p-sm text-ink-gray-6">{{ card.body }}</span>
                <span class="mt-3 block text-sm-semibold tabular-nums text-ink-gray-7">{{ card.note }}</span>
              </span>
              <span class="lucide-arrow-right size-4 shrink-0 text-ink-gray-5 rtl:-scale-x-100" aria-hidden="true" />
            </span>
          </button>
        </div>
      </div>

      <div v-else-if="view === 'pick'" class="neo-take-list"><ErpnextPickStep /></div>

      <div v-else-if="view === 'run'" class="space-y-6">
        <template v-if="!isSettled">
          <div>
            <h2 class="text-lg-semibold text-ink-gray-9">{{ __('Adding your products') }}</h2>
            <p class="mt-1.5 text-p-base text-ink-gray-6">{{ __('You can close this window, it goes on.') }}</p>
          </div>
          <div class="rounded-5 border border-outline-gray-1 p-5">
            <div class="flex items-center gap-3">
              <Spinner class="size-4" />
              <span class="text-base tabular-nums text-ink-gray-8">
                {{ status?.total ? __('{0} of {1} items done', [status.done, status.total]) : __('One moment…') }}
              </span>
            </div>
            <Progress :value="runPercent(status)" size="sm" class="mt-3" />
          </div>
          <Alert
            v-if="imp.erpnext.poll === 'stalled'"
            theme="amber"
            :description="__('This is taking longer than usual. It may still be running.')"
            :primary-action="{ label: __('Check again'), onClick: resumeErpnextPolling }"
          />
          <Button icon-left="lucide-plus" :label="__('Create a new product')" @click="openNewProduct" />
        </template>

        <ImportResult
          v-else-if="imp.phase === 'failed'"
          :failed="!imp.erpnext.otherImportRunning"
          :waiting="imp.erpnext.otherImportRunning"
          :title="failedTitle"
          :body="imp.erpnext.error || __('It stopped before the end. The products already added are kept: add the others again.')"
        >
          <Button :label="__('Close')" @click="close" />
          <Button variant="solid" theme="gray" icon-left="lucide-arrow-left rtl:-scale-x-100" :label="__('Back to items')" @click="backToList" />
        </ImportResult>

        <template v-else>
          <ImportResult :published="published" :title="addedTitle(status?.created ?? 0, published)" :body="summary">
            <template v-if="published == null && ready">
              <Button :label="__('Later', null, 'Button')" @click="viewProducts" />
              <Button variant="solid" theme="gray" :label="putOnlineLabel(ready)" :loading="publishImportAction.loading" @click="putOnline" />
            </template>
            <Button v-else-if="!addedRequest.loading" variant="solid" theme="gray" :label="__('View products')" @click="viewProducts" />
          </ImportResult>

          <div v-if="addedRequest.loading && !products.length" class="flex justify-center py-6"><Spinner class="size-5" /></div>
          <ul v-else-if="products.length" class="m-0 list-none divide-y divide-outline-gray-1 overflow-hidden rounded-5 border border-outline-gray-1 p-0">
            <li v-for="product in products" :key="product.item_template" class="flex flex-wrap items-center gap-3 px-4 py-3">
              <Thumb :image="product.image" />
              <div class="min-w-0 flex-1 basis-40">
                <div class="truncate text-base text-ink-gray-8">{{ product.title }}</div>
                <DotList class="mt-0.5 text-sm text-ink-gray-6" :parts="factsOf(product)" />
              </div>
              <span class="neo-pill shrink-0" :class="`neo-pill--${stateOf(product).tone}`">{{ stateOf(product).label }}</span>
              <Button
                class="shrink-0"
                :label="product.needs_price ? __('Give a price') : __('Open its page')"
                :aria-label="`${product.needs_price ? __('Give a price') : __('Open its page')} · ${product.title}`"
                @click="openProduct(product.item_template)"
              />
            </li>
          </ul>

          <ImportRowList
            v-if="folded.length"
            tone="warning"
            :title="folded.length === 1 ? __('1 item has more than {0} options', [MAX_PRODUCT_OPTIONS]) : __('{0} items have more than {1} options', [folded.length, MAX_PRODUCT_OPTIONS])"
            :entries="folded"
          />
          <ImportRowList
            v-if="failures.length"
            :title="failures.length === 1 ? __('1 item was not added') : __('{0} items were not added', [failures.length])"
            :entries="failures"
          />
        </template>
      </div>
    </div>

    <template v-if="view === 'choice' || view === 'pick'" #footer="{ buttonSize }">
      <p v-if="view === 'choice'" class="flex flex-wrap items-center gap-x-2 gap-y-1 text-p-sm text-ink-gray-6">
        <span>{{ __('Many products in an Excel or CSV file?') }}</span>
        <button type="button" class="neo-link" @click="openSheetImport">{{ __('Import a sheet') }}</button>
      </p>
      <div v-else class="flex flex-col gap-3 sm:flex-row sm:items-center">
        <p class="min-w-0 flex-1 text-p-sm" :class="pickBlocker ? 'text-ink-gray-7' : 'text-ink-gray-6 max-sm:hidden'" aria-live="polite">
          {{ pickBlocker || __('Items already in the shop are not in this list.') }}
        </p>
        <div class="flex gap-2 sm:ms-auto sm:items-center">
          <Button class="shrink-0" :size="buttonSize" icon-left="lucide-arrow-left rtl:-scale-x-100" :label="__('Back')" @click="adding.view = 'choice'" />
          <Button
            class="tabular-nums max-sm:min-w-0 max-sm:flex-1"
            :size="buttonSize"
            variant="solid"
            theme="gray"
            :disabled="Boolean(pickBlocker)"
            :label="takeLabel(ticked)"
            @click="takeTicked"
          />
        </div>
      </div>
    </template>
  </DialogShell>
</template>

<style scoped>
/* The import's tip on a second run: the line at the foot of this window says it for one product. */
.neo-take-list :deep(> * > [data-layout]:last-child) {
  display: none;
}
</style>
