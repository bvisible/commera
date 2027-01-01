<script setup>
import { isStorefrontPublished } from '../data/storefront'
import { listRoute } from '../utils/useListQuery'
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Alert, Button, Dropdown, ScrollArea, Skeleton, toast } from 'frappe-ui' // //// Neoffice — the head draws the breadcrumbs
import AppPageHeader from '../components/AppPageHeader.vue'
import EmptyState from '../components/EmptyState.vue'
import PageBody from '../components/PageBody.vue'
import NeoRecordHead from '../components/neo/NeoRecordHead.vue' // //// Neoffice — see its header
import TakenItemNote from '../components/neo/TakenItemNote.vue' // //// Neoffice — see its header
import ProductShops from '../components/product/ProductShops.vue' // //// Neoffice — see its header
import ProductStock from '../components/product/ProductStock.vue' // //// Neoffice — see its header
import VariantEditor from '../components/VariantEditor.vue'
import VariantJobProgress from '../components/VariantJobProgress.vue'
import ProductShipping from '../components/product/ProductShipping.vue'
import ProductBasics from '../components/product/ProductBasics.vue'
import ProductGiftCard from '../components/product/ProductGiftCard.vue' // //// Neoffice — see its header
import ProductPhotos from '../components/product/ProductPhotos.vue'
import ProductPricing from '../components/product/ProductPricing.vue'
import ProductOrganization from '../components/product/ProductOrganization.vue'
import ProductTax from '../components/product/ProductTax.vue'
import ProductSummaryPanel from '../components/product/ProductSummaryPanel.vue'
import ProductUsedDrawer from '../components/product/ProductUsedDrawer.vue' // //// Neoffice — see its header
import ProductStockSources from '../components/product/ProductStockSources.vue' // //// Neoffice — see its header
import ProductBlocks from '../components/product/ProductBlocks.vue' // //// Neoffice — see its header
import ProductGoogle from '../components/product/ProductGoogle.vue' // //// Neoffice — see its header
import ProductGoogleShopping from '../components/product/ProductGoogleShopping.vue' // //// Neoffice — see its header
import ProductBrand from '../components/product/ProductBrand.vue' // //// Neoffice — see its header
import ProductRecommended from '../components/product/ProductRecommended.vue' // //// Neoffice — see its header
import ProductSection from '../components/product/ProductSection.vue' // //// Neoffice — the card of how a product with variants sells
import ProductSelling from '../components/product/ProductSelling.vue' // //// Neoffice — see its header
import ProductSpecifications from '../components/product/ProductSpecifications.vue' // //// Neoffice — see its header
import { GIFT_CARD_TABS } from '../data/giftCardTabs' // //// Neoffice
import { SHEET_FIELDS, isBarcode, isDelay, sheetFieldsToSave, sheetPayload } from '../data/productSheet' // //// Neoffice — see its header
import { useSectionTabs } from '../utils/sectionTabs' // //// Neoffice — tabs replace upstream's links to the sections (ProductSectionNav)
import { hasNoStock, lowStockRows, productFromResponse } from '../components/product/productDetail'
import PluginActionDialog from '../components/PluginActionDialog.vue'
import PluginSlot from '../components/PluginSlot.vue'
import { createQueuedReload, useAdminRead, useAdminAction, trySubmit } from '../data/api'
import { errorMessage } from '../data/errors'
import { erpnextLink } from '../data/erpnext'
import { bareMoney, symbolFor } from '../data/format' // //// Neoffice — the head's figure
import {
  SPEC_FIELDS,
  hasPrice,
  originalPriceError,
  priceInputRates,
  priceInputs,
  productOptions,
  sharedValues,
  useProductStats,
  titleLengthError,
} from '../data/product'
import { deleteProduct, setProductRestockLevel } from '../data/productActions'
import { changedFields, rebaseDraft, storedDraft } from '../data/productDraft'
import { useRecordPlugins } from '../data/recordPlugins'
import RecordActivity from '../components/RecordActivity.vue'
import { __ } from '../data/translation'
import { bindProductRequestVariantJob, useProductVariantJob } from '../data/variantJob'
import { useIsMobile } from '../utils/useIsMobile'
import { useUnsavedGuard } from '../utils/useUnsavedGuard'
import { asDropdownOptions, buildProductActions, storefrontUrl } from '../ia/productActions'

const route = useRoute()
const router = useRouter()

// Edits the product form makes, next to comments; stock and price live on other records.
const PRODUCT_ACTIVITY = ['comment', 'attachment_log', { version: ['item_name', 'description', 'disabled'] }]

const productRequest = useAdminRead('catalog.get_product', {
  params: () => ({ item_template: route.params.id }),
  refetch: true,
})
bindProductRequestVariantJob(productRequest)

// The server's answer only. What the merchant is typing lives in `draft` below, so the reload
// every photo, option, price and stock write triggers can never overwrite it.
const product = computed(() => {
  const data = productRequest.data
  // //// Neoffice — the field list is built in productDetail.js, where a test reads it. Upstream's `can_edit_options` also
  // //// waits for a running variant job: kept here on top of it.
  return data ? { ...productFromResponse(data), can_edit_options: data.can_edit_options && !activeVariantJob.running.value } : null
})

const reloadProduct = createQueuedReload(productRequest)
const activeVariantJob = useProductVariantJob(() => route.params.id, {
  onSettled: () => reloadProduct(),
})

const isLive = computed(() => product.value?.status === 'live')
const tracksStock = computed(() => product.value?.tracks_stock !== false)
const isGiftCard = computed(() => Boolean(product.value?.is_gift_card))
const stats = useProductStats(product)

// No color and no size: the product sells as one item, so its price and stock are edited on the
// page instead of through a variant named after the placeholder.
function isSingleItem(data) {
  const { options, sizes } = productOptions(data)
  return !options.length && !sizes.length && data.variants.length === 1 && data.variants[0].sizes.length === 1
}

const singleItem = computed(() => (product.value && isSingleItem(product.value) ? product.value.variants[0] : null))
const hasSizes = computed(() => Boolean(product.value?.variants.some((variant) => variant.sizes.length)))

const BASIC_FIELDS = ['title', 'description', 'category', 'collections', 'tax_template', 'gst_hsn_code']
const PRICE_FIELDS = ['price', 'originalPrice']

const allSizes = (data) => data.variants.flatMap((variant) => variant.sizes)
const shared = computed(() => (product.value ? sharedValues(allSizes(product.value)) : { values: {}, varies: [] }))

function storedValues(data) {
  const { values } = sharedValues(allSizes(data))
  const fields = [...BASIC_FIELDS, ...SPEC_FIELDS, ...SHEET_FIELDS] // //// Neoffice — SHEET_FIELDS, data.sheet
  let draftValues = { ...data, ...data.sheet, ...data.google, tax_template: data.tax?.tax_template ?? '', gst_hsn_code: data.tax?.gst_hsn_code ?? '', ...values }
  if (isSingleItem(data)) {
    draftValues = { ...draftValues, ...priceInputs(data.variants[0].sizes[0]) }
    fields.push(...PRICE_FIELDS)
  }
  return storedDraft(draftValues, fields)
}

const stored = ref(null)
const draft = ref(null)
const draftProductId = ref(null)

watch(
  () => productRequest.data,
  (data) => {
    if (!data) return
    const next = storedValues(data)
    if (draftProductId.value === data.name) {
      draft.value = rebaseDraft(draft.value, stored.value, next)
    } else {
      draft.value = storedDraft(next, Object.keys(next))
      draftProductId.value = data.name
    }
    stored.value = next
  },
  { immediate: true },
)

const changed = computed(() => (draft.value ? changedFields(draft.value, stored.value) : []))
//// Neoffice — the ticks of the « Shops » card are part of the page's draft: Save writes them, Discard puts them back.
const shopsCard = ref(null)
//// Neoffice — a gift card has amounts, a drawing and an email in place of a price, photos and a stock (ProductGiftCard).
const giftCard = ref(null)
const isDirty = computed(() => changed.value.length > 0 || Boolean(shopsCard.value?.isDirty) || Boolean(giftCard.value?.isDirty))

const titleError = computed(() =>
  (draft.value?.title ?? '').trim() ? titleLengthError(draft.value.title) : __('Enter a title.'),
)
const priceError = computed(() =>
  changed.value.includes('price') && !hasPrice(draft.value.price) ? __('Enter a price above zero.') : '',
)
const originalPriceMessage = computed(() =>
  changed.value.some((field) => PRICE_FIELDS.includes(field)) ? originalPriceError(draft.value) : '',
)
//// Neoffice — see data/productSheet.js
const hasBarcodeError = computed(() => changed.value.includes('barcodes') && draft.value.barcodes.some((row) => row.barcode && !isBarcode(row.barcode)))
const hasErrors = computed(() => Boolean(titleError.value || priceError.value || originalPriceMessage.value || giftCard.value?.error || hasBarcodeError.value || !isDelay(draft.value?.lead_time_days))) // //// Neoffice

const updateAction = useAdminAction('catalog.update_product')
const priceAction = useAdminAction('catalog.set_variant_price')
const sheetAction = useAdminAction('product_sheet.save_product_sheet') // //// Neoffice
const allVariantsAction = useAdminAction('catalog.save_all_variant_values')
const publishAction = useAdminAction('catalog.set_product_published')
const saving = ref(false)

// Writes only the fields that changed. The prices go first: a refused price must not leave the
// title saved and the merchant unsure which half went through.
async function save() {
  if (!isDirty.value || hasErrors.value || saving.value) return
  const submitted = { ...draft.value }
  const fields = changed.value
  const basics = fields.filter((field) => BASIC_FIELDS.includes(field))
  saving.value = true
  const savedFields = []
  try {
    if (fields.some((field) => PRICE_FIELDS.includes(field))) {
      const priced = await trySubmit(priceAction, {
        style_attribute_variant: singleItem.value.name,
        ...priceInputRates(submitted),
      })
      if (!priced) return
      savedFields.push(...PRICE_FIELDS)
    }
    const specFields = fields.filter((field) => SPEC_FIELDS.includes(field))
    if (specFields.length) {
      const applied = await trySubmit(allVariantsAction, {
        item_template: product.value.id,
        ...Object.fromEntries(specFields.map((field) => [field, Number(submitted[field]) || 0])),
      })
      if (!applied) return
      savedFields.push(...specFields)
    }
    if (basics.length) {
      const updated = await trySubmit(updateAction, {
        item_template: product.value.id,
        ...Object.fromEntries(basics.map((field) => [field, submitted[field]])),
      })
      if (!updated) return
      savedFields.push(...basics)
    }
    //// Neoffice — see data/productSheet.js
    const sheetFields = sheetFieldsToSave(fields, submitted)
    if (sheetFields.length) {
      if (!(await trySubmit(sheetAction, { item_template: product.value.id, sheet: sheetPayload(submitted, sheetFields) }))) return
      savedFields.push(...sheetFields)
    }
    if (giftCard.value?.isDirty && !(await giftCard.value.save())) return //// Neoffice
    //// Neoffice — last: a refusal (it must stay in one shop) is said in the card and leaves the rest saved.
    if (shopsCard.value?.isDirty && !(await shopsCard.value.save())) {
      tab.value = 'details'
      return
    }
    toast.success(__('Saved'))
  } finally {
    // What was written becomes the stored base, so the reload below rebases those fields clean
    // while anything typed during the request stays a change.
    if (savedFields.length) {
      stored.value = { ...stored.value, ...Object.fromEntries(savedFields.map((field) => [field, submitted[field]])) }
      reloadProduct()
    }
    saving.value = false
    // A refused Save keeps Save on screen, but its spinner disabled it and the browser dropped focus
    // to the page; a keyboard user gets it back, as after a refused Publish.
    if (isDirty.value) refocus(saveButton)
  }
  // Reached only when every write took (a refusal returns above); with nothing typed meanwhile,
  // Save and Discard are gone from the header.
  if (!isDirty.value) {
    draftVersion.value += 1
    focusMoreActions()
  }
}

// Save/Discard unmount on finish; move focus to More actions (not Publish) so Enter cannot auto-publish.
const moreActionsButton = ref(null)
// A reset or saved draft starts its form afresh: see ProductPricing's PriceFields key.
const draftVersion = ref(0)

async function focusMoreActions() {
  await nextTick()
  if (document.activeElement && document.activeElement !== document.body) return
  moreActionsButton.value?.$el?.focus({ preventScroll: true })
}

function discard() {
  draft.value = storedDraft(stored.value, Object.keys(stored.value))
  shopsCard.value?.discard() //// Neoffice
  giftCard.value?.discard() //// Neoffice
  draftVersion.value += 1
  focusMoreActions()
}

useUnsavedGuard({
  dirty: isDirty,
  title: __('Discard unsaved changes?'),
  message: __('The changes to this product have not been saved.'),
  confirmLabel: __('Discard'),
  skipUpdate: (to) => to.params.id === route.params.id,
})

// The server skips a color that is not ready rather than refusing, so a product is publishable once
// one color has none of its blockers (catalog.get_publish_blockers).
const publishBlocker = computed(() => {
  if (!product.value || isLive.value || product.value.status === 'archived' || activeVariantJob.running.value) return ''
  const variants = product.value.variants
  if (variants.some((variant) => !variant.blockers?.length)) return ''
  return variants[0]?.blockers?.[0] ?? __('Add a size before you publish.')
})

// publishBlocker reads the first color, so the price link follows that same color.
const isMissingPrice = computed(() => {
  const sizes = publishBlocker.value ? (product.value.variants[0]?.sizes ?? []) : []
  return sizes.length > 0 && sizes.some((size) => !hasPrice(priceInputs(size).price))
})

const variantEditor = ref(null)

// Focus the page price input for single items, or open the first unpriced variant's editor.
async function goToPrice() {
  tab.value = singleItem.value ? 'price' : 'variants' //// Neoffice — the field is on one of the tabs
  await afterTab()
  if (!singleItem.value) {
    if (!isMobile.value) document.getElementById('product-variants')?.scrollIntoView({ block: 'start' })
    variantEditor.value?.openFirstUnpriced()
    return
  }
  const section = document.getElementById('product-pricing')
  section?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  section?.querySelector('input')?.focus({ preventScroll: true })
}

// Gray subtle, not the Alert's default amber label: amber ink on the Alert's gray-1 surface measures
// 3.0:1 in light mode. Naming a variant and theme is what makes frappe-ui skip that override.
const addPriceAction = computed(() =>
  isMissingPrice.value ? { label: __('Add price'), variant: 'subtle', theme: 'gray', onClick: goToPrice } : undefined,
)

// Disabled loading buttons drop keyboard focus to document.body; restore it once the request settles.
const statusButton = ref(null)

const saveButton = ref(null)

async function refocus(button) {
  await nextTick()
  if (document.activeElement && document.activeElement !== document.body) return
  button.value?.$el?.focus({ preventScroll: true })
}

// Unpublish is in More actions, so after it focus goes back to that menu's button.
const refocusStatusButton = () => refocus(statusButton.value ? statusButton : moreActionsButton)

async function togglePublish() {
  const publish = !isLive.value
  const toggled = await trySubmit(publishAction, { item_template: product.value.id, publish })
  refocusStatusButton()
  if (!toggled) return
  const result = publishAction.data
  reloadProduct()
  if (result.skipped.length) {
    const options = result.skipped.map((skipped) => skipped.option).join(', ')
    const reasons = [...new Set(result.skipped.flatMap((skipped) => skipped.blockers))].join('. ')
    toast.warning(__('Published, except {0}. {1}.', [options, reasons]))
  } else if (publish && !isGiftCard.value && !product.value.variants.some((variant) => variant.images.length)) {
    toast.warning(__('Published, but without a photo: buyers see an empty square.')) //// Neoffice
  } else {
    toast.success(publish ? publicationLabel.value : __('Not published. Shoppers cannot see it.'))
  }
}

async function toggleArchive() {
  const disabled = product.value.status !== 'archived'
  const willBeLive = !disabled && product.value.variants.some((variant) => variant.is_published)
  const saved = await trySubmit(updateAction, { item_template: product.value.id, disabled: disabled ? 1 : 0 })
  refocusStatusButton()
  if (!saved) return
  toast.success(
    disabled
      ? __('Archived')
      : willBeLive
        ? __('Restored and published')
        : __('Restored as not published'),
  )
  reloadProduct()
}

// Keep one status button element across Restore/Unpublish/Publish so toggling does not drop focus.
const statusAction = computed(() => {
  if (product.value?.status === 'archived') {
    return { label: __('Restore'), icon: 'lucide-archive-restore', variant: 'subtle', loading: updateAction.loading, disabled: false, onClick: toggleArchive }
  }
  if (isLive.value) {
    return { label: __('Unpublish'), icon: 'lucide-eye-off', variant: 'subtle', loading: publishAction.loading, disabled: false, onClick: togglePublish }
  }
  return {
    label: __('Put online'), //// Neoffice — the words of « Add product » and of the item's form
    icon: 'lucide-eye',
    variant: 'solid',
    loading: publishAction.loading,
    disabled: Boolean(publishBlocker.value || activeVariantJob.running.value),
    onClick: togglePublish,
  }
})

//// Neoffice — a used unit is one of a new product: not of a gift card, of an archived product, nor of another used unit.
const isSellingUsed = ref(false)
const canSellUsed = computed(
  () => !isGiftCard.value && product.value.status !== 'archived' && !['Refurbished', 'Second-hand'].includes(product.value.sheet.condition) && product.value.variants.some((variant) => variant.sizes.length),
)

const actions = computed(() =>
  product.value
    ? buildProductActions(product.value, router, {
        onToggleArchive: toggleArchive,
        onDelete: () => deleteProduct(product.value.id),
        onSetRestockLevel: (level) => setProductRestockLevel(product.value.id, level),
        onReload: reloadProduct,
        onSellUsed: canSellUsed.value ? () => (isSellingUsed.value = true) : null, //// Neoffice
        // A menu item unmounts with its menu, so a dialog it opened returns focus to the menu's button.
        returnFocus: () => moreActionsButton.value?.$el?.focus({ preventScroll: true }),
      })
    : { groups: [] },
)

const { cards, actionGroup, openAction, record, reload: reloadPlugins } = useRecordPlugins(
  'product',
  'Item',
  () => route.params.id,
  { onReload: reloadProduct },
)

//// Neoffice — no `hasRail`: the cards follow the page's own width (.neo-record).
// Unpublish takes the product off sale, so it waits in More actions rather than leading the header.
const statusGroup = computed(() =>
  isLive.value
    ? { group: __('Status'), options: [{ label: statusAction.value.label, icon: statusAction.value.icon, onClick: statusAction.value.onClick }] }
    : null,
)
// The full record in ERPNext is a last resort for a small shop owner, so it comes last.
const erpnextGroup = computed(() => ({
  group: 'ERPNext',
  hideLabel: true,
  options: [
    {
      label: __('Open in ERPNext'),
      icon: 'lucide-external-link',
      onClick: () => window.open(erpnextLink('Item', product.value.id), '_blank', 'noopener'),
    },
  ],
}))
const moreActions = computed(() =>
  [statusGroup.value, ...asDropdownOptions(actions.value.groups), actionGroup.value, erpnextGroup.value].filter(Boolean),
)

// A live product with sizes out or running low leads with Add stock: that is the work it is asking for.
const needsStockRows = computed(() => (isLive.value && !isGiftCard.value ? lowStockRows(product.value) : [])) // //// Neoffice — a card has none
const productPricing = ref(null)

function openStock(row) {
  if (singleItem.value) {
    document.getElementById('product-pricing')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    productPricing.value?.openAddStock()
  } else variantEditor.value?.openAddStock(row?.id)
}

// A product with no stock at all gets every size in one Add stock; otherwise the emptiest size first.
const addStockFromHeader = () => openStock(hasNoStock(product.value) ? null : needsStockRows.value[0])

//// Neoffice — the page in tabs (design boards 04 and 21), upstream has one long page with links to its sections. A pane left is
//// hidden, never closed: what was typed in it stays. The tab with a field to fix says so.
//// Neoffice — upstream's tabs in two parts: a gift card has its own in the place of the sizes and the stock.
const productTabs = computed(() =>
  [
    (product.value?.options?.length || product.value?.can_edit_options) && { id: 'variants', label: __('Variants') },
    hasSizes.value && tracksStock.value && { id: 'stock', label: __('Stock') },
  ].filter(Boolean),
)
//// Neoffice — the blocks of the form, in the order of the page.
const sectionTabs = computed(() =>
  [
    { id: 'price', label: __('Price'), section: 'product-pricing', alert: Boolean(priceError.value || originalPriceMessage.value) },
    product.value?.variants.length && { id: 'photos', label: __('Photos'), section: 'product-photos' },
    hasSizes.value && { id: 'shipping', label: __('Shipping'), section: 'product-shipping' },
    //// Neoffice — the specifications, and Google: a product with nothing to sell yet has no page there
    { id: 'specifications', label: __('Specifications', null, 'Product page'), section: 'product-specifications' },
    { id: 'google', label: 'Google', section: product.value?.variants.length ? 'product-google' : 'product-google-shopping', alert: hasBarcodeError.value },
  ].filter(Boolean),
)
//// Neoffice — see productTabs
const tabs = computed(() =>
  [
    { id: 'details', label: __('Details'), alert: isDirty.value && Boolean(titleError.value || giftCard.value?.error) },
    ...(isGiftCard.value ? GIFT_CARD_TABS : [...sectionTabs.value, ...productTabs.value]),
    { id: 'activity', label: __('Activity') },
  ],
)
//// Neoffice
const body = ref(null)
const { tab, pane, afterTab } = useSectionTabs(tabs, body)

const storeUrl = computed(() => (product.value ? storefrontUrl(product.value) : null))
const openStore = () => window.open(storeUrl.value, '_blank', 'noopener')

const publicationLabel = computed(() => {
  if (!isStorefrontPublished.value) return __('Published · Store private')
  if (!tracksStock.value) return __('Published')
  return stats.value.onHand > 0 ? __('Published') : __('Published · Out of stock')
})
const statusLabels = { draft: __('Not online'), archived: __('Archived') } //// Neoffice — as its button, « Put online »

const isMobile = useIsMobile()
//// Neoffice — what the head says (design board 04): the shop, the list, the state, the code and the category, the public price.
const parents = computed(() => [
  { label: __('Shop'), route: '/' },
  { label: __('Products'), route: listRoute('/products') },
])
//// Neoffice — what has no stock (a service, a gift card): published is enough for it.
const headState = computed(() => {
  if (!isLive.value) return { label: statusLabels[product.value.status], tone: product.value.status === 'draft' ? 'warn' : 'muted' }
  return { label: publicationLabel.value, tone: isStorefrontPublished.value && (!tracksStock.value || stats.value.onHand > 0) ? 'success' : 'warn' }
})
const headMeta = computed(() => [product.value.id, product.value.category].filter(Boolean).join(' · '))
//// Neoffice — the price of a gift card is the range of its amounts.
const headPrice = computed(() => {
  if (isGiftCard.value) return giftCard.value?.priceRange ?? ''
  if (product.value.sheet.price_on_request) return __('On request', null, 'The price of a product') //// Neoffice
  const { priceLow: low, priceHigh: high } = stats.value
  if (!hasPrice(low)) return ''
  return low === high ? bareMoney(low) : `${bareMoney(low)} – ${bareMoney(high)}`
})

// Another product opening in this component needs no reload of its own: `refetch` re-runs the read
// when its params change, and a second request here would abort that one.

// Distinguish fetch errors from missing records without re-toasting (useAdminRead already toasts errors).
const loadFailure = computed(() =>
  productRequest.error
    ? {
        icon: 'lucide-triangle-alert',
        title: __('Could not load this product'),
        description: errorMessage(productRequest.error),
      }
    : {
        icon: 'lucide-search-x',
        title: __('Product not found'),
        description: __('No product matches {0}. It may have been deleted or renamed.', [route.params.id]),
      },
)
</script>

<template>
  <template v-if="product && draft">
    <!-- //// Neoffice — the record's band and its tabs replace upstream's single row; the actions are the same. -->
    <NeoRecordHead
      v-model:tab="tab"
      :title="product.title"
      :parents="parents"
      :state="headState"
      :meta="headMeta"
      :figure="headPrice"
      :figure-label="`${symbolFor()} · ${__('Public price')}`"
      :tabs="tabs"
    >
      <template #actions>
        <!-- //// Neoffice — the store's link is here: upstream has it in the title -->
        <Button
          v-if="storeUrl"
          class="shrink-0 max-sm:hidden"
          variant="ghost"
          icon="lucide-external-link"
          :label="isLive && isStorefrontPublished ? __('View on store') : __('Preview on store')"
          :tooltip="isLive && isStorefrontPublished ? __('View on store') : __('Preview on store')"
          @click="openStore"
        />
        <!-- //// Neoffice — one row of actions: upstream closes the title's slot here -->
        <!-- align="end": start-aligned, the menu overran the window and frappe-ui's collision
             handling pushed it flush against the screen edge. -->
        <Dropdown :options="moreActions" align="end">
          <Button ref="moreActionsButton" icon="lucide-ellipsis" :label="__('More actions')" />
        </Dropdown>
        <template v-if="isDirty">
          <span v-if="hasErrors" class="hidden text-p-sm text-ink-red-7 md:inline">
            {{ __('Fix the highlighted fields to save.') }}
          </span>
          <Button :label="__('Discard')" variant="subtle" theme="gray" :disabled="saving" @click="discard" />
          <Button
            ref="saveButton"
            :label="__('Save')"
            variant="solid"
            theme="gray"
            :loading="saving"
            :disabled="hasErrors"
            @click="save"
          />
        </template>
        <!-- Publish and Restore are what a draft or an archived product is waiting for; a live one
             leads with Add stock when sizes need it, and otherwise needs nothing pressed. -->
        <Button
          v-else-if="!isLive"
          ref="statusButton"
          :label="statusAction.label"
          :variant="statusAction.variant"
          theme="gray"
          :loading="statusAction.loading"
          :disabled="statusAction.disabled"
          @click="statusAction.onClick"
        />
        <Button
          v-else-if="needsStockRows.length"
          :label="__('Add stock')"
          icon-left="lucide-package-plus"
          variant="solid"
          theme="gray"
          @click="addStockFromHeader"
        />
      </template>
    </NeoRecordHead><!-- //// Neoffice -->

    <!-- //// Neoffice — one pane, its cards by tab (design board 04); upstream scrolls the form and a rail apart. v-show: a tab left
         keeps what was typed in it. Not a scroll area on a phone, where the app's main column scrolls. -->
    <div class="flex min-h-0 flex-1 sm:overflow-hidden">
      <ScrollArea v-scroll-fade class="min-w-0 flex-1 max-sm:!overflow-visible" viewport-class="max-sm:!overflow-visible">
        <!-- //// Neoffice -->
        <div ref="body" class="neo-record">
          <div v-if="activeVariantJob.progress.value || publishBlocker" class="mb-4 space-y-3">
            <VariantJobProgress
              v-if="activeVariantJob.progress.value"
              :progress="activeVariantJob.progress.value"
              :retrying="activeVariantJob.retrying.value"
              @retry="activeVariantJob.retry"
            />
            <Alert v-if="publishBlocker" theme="amber" :title="publishBlocker" :primary-action="addPriceAction" />
          </div>
          <TakenItemNote v-if="!isLive" :product="product" /><!-- //// Neoffice — see its header -->
          <!-- //// Neoffice — a phone's row has no room for it -->
          <p v-if="isDirty && hasErrors" class="m-0 mb-3 text-p-sm text-ink-red-7 md:hidden">
            {{ __('Fix the highlighted fields to save.') }}
          </p>

          <!-- //// Neoffice — the parts of a gift card are on every tab but the activity: each tab shows its own. -->
          <div v-show="pane === 'details' || (isGiftCard && pane !== 'activity')" class="neo-record__columns" role="tabpanel" :aria-label="__('Details')">
            <div class="neo-record__main">
              <!-- //// Neoffice — shows-item-text: see ProductBasics -->
              <ProductBasics v-show="pane === 'details'" :draft="draft" :title-error="titleError" :shows-item-text="product.sheet?.shows_item_text ?? null" />
              <ProductGiftCard v-if="isGiftCard" ref="giftCard" :key="product.id" :tab="tab" :saving="saving" />
              <!-- //// Neoffice — the price, the photos and the parcel are not those of a gift card (ProductGiftCard). -->
              <ProductPricing
                v-if="singleItem && !isGiftCard"
                ref="productPricing"
                :key="singleItem.name"
                :product="product"
                :draft="draft"
                :draft-version="draftVersion"
                :price-error="priceError"
                :original-price-error="originalPriceMessage"
                @received="reloadProduct"
              >
                <ProductSelling class="mt-4" :draft="draft" :sheet="product.sheet" />
              </ProductPricing>
              <!-- //// Neoffice — the prices of a product with variants are on their own tab: what holds for all of them is here. -->
              <ProductSection
                v-else-if="!isGiftCard"
                id="product-pricing"
                :title="__('Price and stock')"
                :hint="tabs.some((row) => row.id === 'variants') ? __('Each variant has its own, on the Variants tab. What is chosen here holds for all of them.') : ''"
              >
                <ProductSelling :draft="draft" :sheet="product.sheet" />
              </ProductSection>
              <!-- //// Neoffice — the same: not for a gift card. -->
              <ProductPhotos v-if="product.variants.length && !isGiftCard" :product="product" @saved="reloadProduct" />
              <ProductShipping
                v-if="hasSizes && !isGiftCard"
                :draft="draft"
                :varies="shared.varies"
                :has-variants="!singleItem"
                :box-only="Boolean(singleItem)"
              />
              <!-- //// Neoffice — what the page says under the description (design board 21). -->
              <template v-if="!isGiftCard">
                <ProductSpecifications :draft="draft" :item="product.id" />
                <ProductBlocks
                  id="product-tabs"
                  v-model="draft.tabs"
                  :title="__('Tabs', null, 'Texts of a product page that open')"
                  :hint="__('To open, under the description. Those of every product are set in the theme editor.')"
                  icon="lucide-file-text"
                  :words="{ add: __('Add a tab'), edit: __('Edit the tab'), name: __('Care') }"
                />
                <ProductBlocks
                  id="product-offers"
                  v-model="draft.offers"
                  :title="__('Notices', null, 'Messages of a product page')"
                  :hint="__('A message in sight on the page. A price cut is made in Discounts.')"
                  icon="lucide-gift"
                  :words="{ add: __('Add a notice'), edit: __('Edit the notice'), name: __('Free engraving') }"
                  has-subtitle
                />
                <ProductRecommended :draft="draft" :item="product.id" />
                <!-- //// Neoffice — design board 24. -->
                <ProductGoogle v-if="draft.google_pages.length" :draft="draft" :google="product.google" :title="product.title" />
                <ProductGoogleShopping :draft="draft" :product="product" @open-tab="tab = $event" />
              </template>
              <!-- //// -->
            </div>
            <div class="neo-record__side">
              <!-- //// Neoffice — the shops that sell it (design board 04). -->
              <ProductShops ref="shopsCard" :key="product.id" :item="product.id" :saving="saving" :published="isLive" :range="isGiftCard ? headPrice : ''" />
              <ProductOrganization :draft="draft" />
              <ProductBrand v-if="!isGiftCard" :draft="draft" /><!-- //// Neoffice -->
              <ProductTax :draft="draft" :product="product" />
              <!-- //// Neoffice -->
              <p v-if="isGiftCard" class="neo-note m-0">
                <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span>{{ __('Sold without VAT, a card has it counted when it is used. Sold with VAT, it is a discount when it is used.') }}</span>
              </p>
              <!-- //// Neoffice — its sales and stock say nothing of a gift card. -->
              <ProductSummaryPanel
                v-if="!isGiftCard"
                class="neo-card !p-0"
                :product="product"
                :stats="stats"
                :is-live="isLive"
                :is-single-item="Boolean(singleItem)"
                @open-stock="openStock"
              />
              <PluginSlot v-if="cards.length" :entries="cards" :record="record" frame="stack" @reload="reloadPlugins" />
            </div>
          </div>

          <!-- //// Neoffice -->
          <div v-show="pane === 'variants'" role="tabpanel" :aria-label="__('Variants')">
            <VariantEditor ref="variantEditor" :product="product" @saved="reloadProduct" />
            <!-- //// Neoffice — shipping, collections and tax are on the first tab -->
          </div>

          <!-- //// Neoffice -->
          <div v-if="hasSizes && tracksStock && !isGiftCard" v-show="pane === 'stock'" class="neo-record__main" role="tabpanel" :aria-label="__('Stock')">
            <ProductStock :product="product" @open="openStock" @saved="reloadProduct" />
            <!-- The store and supplier stocks of this product, where the shop sells from several. -->
            <ProductStockSources :key="product.id" :item="product.id" />
          </div>

          <!-- //// Neoffice -->
          <div v-show="pane === 'activity'" class="neo-card" role="tabpanel" :aria-label="__('Activity')">
            <RecordActivity
              :key="product.id"
              doctype="Item"
              :name="product.id"
              :visible-types="PRODUCT_ACTIVITY"
              :empty-label="__('No comments or changes yet.')"
            />
          </div>
          <!-- //// Neoffice -->
        </div>
      </ScrollArea>
    </div>
    <!-- //// -->

    <ProductUsedDrawer v-if="canSellUsed" v-model:open="isSellingUsed" :product="product" /><!-- //// Neoffice -->
    <PluginActionDialog v-model:entry="openAction" :record="record" @reload="reloadPlugins" />
  </template>

  <!-- //// Neoffice — the band is there from the first frame, its name being the only thing known. -->
  <template v-else-if="productRequest.loading">
    <NeoRecordHead v-model:tab="tab" :title="route.params.id" :parents="parents" :tabs="tabs" loading />
    <div class="min-h-0 flex-1 sm:overflow-hidden">
      <div class="neo-record">
        <div class="neo-record__columns">
          <div v-for="column in 2" :key="column" :class="column === 1 ? 'neo-record__main' : 'neo-record__side'">
            <section v-for="placeholder in 3" :key="placeholder" class="neo-card">
              <!-- //// Neoffice -->
              <Skeleton class="h-5 w-32 rounded-4" />
              <Skeleton class="mt-4 h-8 rounded-4" />
              <Skeleton class="mt-3 h-8 rounded-4" />
            </section>
            <!-- //// Neoffice -->
          </div>
        </div>
      </div>
    </div>
  </template>

  <!-- The request has settled with nothing to show. Without this branch a bad id
       or a refusal falls through every branch above and paints an empty screen. -->
  <template v-else>
    <AppPageHeader
      :title="route.params.id"
      :back-to="listRoute('/products')"
      :breadcrumbs="[{ label: __('Products'), route: listRoute('/products') }, { label: route.params.id }]"
    />

    <PageBody width="narrow">
      <EmptyState
        :icon="loadFailure.icon"
        :title="loadFailure.title"
        :description="loadFailure.description"
      >
        <Button :label="__('Back to products')" variant="subtle" theme="gray" route="/products" />
      </EmptyState>
    </PageBody>
  </template>
</template>
