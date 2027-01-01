<!-- //// Neoffice — added file (no upstream equivalent). Upstream's GiftCards.vue shows its own gift card, which is off: no route leads to it.
     Catalogue → Gift cards (design board 11): every card the shop has to honour, whoever sold it. A code is shown by its end;
     the whole one is asked for on the card itself, and that is written down. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button } from 'frappe-ui'
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import ResponsiveButton from '../components/ResponsiveButton.vue'
import GiftCardDrawer from '../components/giftcards/GiftCardDrawer.vue'
import ImportGiftCardsDialog from '../components/giftcards/ImportGiftCardsDialog.vue'
import NewGiftCardDrawer from '../components/giftcards/NewGiftCardDrawer.vue'
import ResourceList from '../components/list/ResourceList.vue'
import NeoMeter from '../components/neo/NeoMeter.vue'
import { useAdminAction } from '../data/api'
import { count, fullMoney, longDate } from '../data/format'
import { cardOrigin, cardShare, cardState, cardsVersion } from '../data/neoGiftCards'
import { __ } from '../data/translation'
import { useResourceList } from '../data/useResourceList'
import { askConfirm } from '../utils/confirmDialog'
import { useBulkAction } from '../utils/useBulkAction'
import { useCreateQuery } from '../utils/useCreateQuery'
import { useIsMobile } from '../utils/useIsMobile'

const TABS = [
  { label: __('All', null, 'Views of the gift cards'), value: 'all', counted: true },
  { label: __('With a balance', null, 'Views of the gift cards'), value: 'with_balance', counted: true },
  { label: __('Used', null, 'Views of the gift cards'), value: 'used', counted: false },
  { label: __('Expired', null, 'Views of the gift cards'), value: 'expired', counted: true },
]
const EMPTY_TABS = {
  with_balance: { title: __('No card with a balance'), description: __('Every card has been used, or is over.') },
  used: { title: __('No card used to the end yet'), description: '' },
  expired: { title: __('No card is over'), description: __('A card whose date has passed keeps its balance here.') },
}
const SORT_CHOICES = [
  { key: 'date', direction: 'desc', label: __('Last sold') },
  { key: 'date', direction: 'asc', label: __('First sold') },
  { key: 'end', direction: 'asc', label: __('Ends first') },
  { key: 'balance', direction: 'desc', label: __('Largest balance') },
]
const FILTER_FIELDS = [
  { fieldname: 'creation', label: __('Sold on'), fieldtype: 'Date' },
  { fieldname: 'valid_upto', label: __('Valid until', null, 'Gift card'), fieldtype: 'Date' },
  { fieldname: 'balance', label: __('Balance', null, 'Left on a gift card'), fieldtype: 'Currency' },
]
const columns = [
  { key: 'card', label: __('Card', null, 'Gift card'), width: { base: 'minmax(0,1fr)', sm: 'minmax(12rem,1.4fr)' }, sortKey: 'date' },
  { key: 'customer', label: __('Customer'), width: 'minmax(8rem,1fr)', hideBelow: 'md' },
  { key: 'value', label: __('Value', null, 'What a gift card was sold for'), width: '7rem', hideBelow: 'lg', align: 'end' },
  { key: 'balance', label: __('Balance', null, 'Left on a gift card'), width: { base: 'auto', sm: '8rem', lg: '13rem' }, align: 'end', sortKey: 'balance' },
  { key: 'valid_upto', label: __('Valid until', null, 'Gift card'), width: '8rem', hideBelow: 'lg', align: 'end', sortKey: 'end' },
  { key: 'state', label: __('State', null, 'State of a gift card'), width: '8rem', hideBelow: 'sm', align: 'end' },
]

const list = useResourceList({
  endpoint: 'gift_cards.get_gift_cards',
  rowsKey: 'cards',
  rowKey: 'ref',
  tabs: TABS,
  defaultTab: 'all',
  emptyTabs: EMPTY_TABS,
  emptyMessages: { searchAll: () => __('No card matches that search') },
  defaultSort: { key: 'date', direction: 'desc' },
  ascSortKeys: ['end'],
  filterFields: FILTER_FIELDS,
  quiet: true,
  params: ({ tab, search, sort, page, pageSize, filters }) => ({
    tab,
    search: search || undefined,
    sort_by: sort.key,
    sort_order: sort.direction,
    conditions: filters.length ? JSON.stringify(filters) : undefined,
    start: (page - 1) * pageSize,
    page_length: pageSize,
  }),
})
watch(cardsVersion, () => list.reload())

const isMobile = useIsMobile()
const route = useRoute()
const router = useRouter()

// The window of a card lives in the address, as a collection's does: Back closes it, a link opens it.
const openedCard = computed(() => route.query.card || '')
const cardRoute = (item) => ({ query: { ...route.query, card: item.ref } })
const openCard = (cardRef) => router.push({ query: { ...route.query, card: cardRef } })
function closeCard() {
  const { card: _, ...query } = route.query
  router.replace({ query })
}

const isCreating = ref(false)
const isImporting = ref(false)
useCreateQuery(() => (isCreating.value = true))

const owed = computed(() => list.request.data?.owed)
const owedLine = computed(() => {
  const { cards, ending, ending_until: until } = owed.value
  return [
    cards === 1 ? __('on 1 card sold online, at the till, given or imported.') : __('on {0} cards sold online, at the till, given or imported.', [count(cards)]),
    ending === 1 ? __('1 ends by {0}.', [longDate(until)]) : ending ? __('{0} end by {1}.', [count(ending), longDate(until)]) : '',
  ].filter(Boolean).join(' ')
})

const switchAction = useAdminAction('gift_cards.set_gift_card_enabled', { quiet: true })
const { running, run } = useBulkAction()
const selectedLabel = (total) => (total === 1 ? __('card ticked') : __('cards ticked'))
async function switchOffSelected() {
  const picked = [...list.selection.value]
  const confirmed = await askConfirm({
    title: picked.length === 1 ? __('Switch off this card?') : __('Switch off these {0} cards?', [picked.length]),
    message: __('Nobody can pay with it any more. Its balance stays, and you can switch it back on.'),
    confirmLabel: __('Switch off'),
    cancelLabel: __('Cancel'),
  })
  if (!confirmed) return
  await run('off', picked, (cardRef) => switchAction.submit({ ref: cardRef, enabled: 0 }), {
    sentences: {
      all: (total) => (total === 1 ? __('1 card switched off') : __('{0} cards switched off', [total])),
      some: (done, total, failed) => __('{0} of {1} cards switched off. {2} failed', [done, total, failed]),
    },
    after: ({ failed }) => {
      list.selection.value = failed.map(({ item }) => item)
      if (!failed.length) list.endSelecting()
      return list.reload()
    },
  })
}
</script>

<template>
  <AppPageHeader :title="__('Gift cards')">
    <template #actions>
      <ResponsiveButton :label="__('Import')" icon="lucide-upload" variant="subtle" theme="gray" size="md" @click="isImporting = true" />
      <Button :label="isMobile ? __('Create') : __('Create a card')" icon-left="lucide-plus" variant="solid" theme="gray" size="md" @click="isCreating = true" />
    </template>
  </AppPageHeader>

  <PageBody>
    <ResourceList
      :list="list"
      :columns="columns"
      row-key="ref"
      :row-route="cardRoute"
      :row-height="{ desktop: 56 }"
      row-class="max-sm:py-3"
      list-class="sm:min-w-[34rem] lg:min-w-[52rem]"
      :search-placeholder="__('Code or customer')"
      filter-doctype="Coupon Code"
      :sort-choices="SORT_CHOICES"
      selectable
      ticks
      :bulk-selected-label="selectedLabel"
      :bulk-empty-label="__('Select cards to act on them')"
      :bulk-busy="Boolean(running)"
      :skeleton="{ thumb: 'size-9', lines: 2 }"
      empty-icon="lucide-gift"
      :empty-title="__('No gift card yet')"
      :empty-description="__('The cards you sell, give or import are listed here, with what is left on each.')"
    >
      <template #banner>
        <p v-if="owed?.cards" class="neo-owed">
          <strong>{{ __('{0} still to honour', [fullMoney(owed.amount)]) }}</strong>, {{ owedLine }}
        </p>
      </template>

      <template #bulk-actions>
        <Button :label="__('Switch off')" icon-left="lucide-ban" variant="solid" theme="gray" :loading="Boolean(running)" @click="switchOffSelected" />
      </template>

      <template #cell-card="{ item }">
        <span class="flex min-w-0 items-center gap-3">
          <span class="neo-giftmark" aria-hidden="true"><span class="lucide-gift size-[18px]" /></span>
          <span class="min-w-0">
            <span class="block truncate text-base-medium tracking-wide text-ink-gray-9">{{ item.code }}</span>
            <span class="neo-line__meta block truncate">
              {{ cardOrigin(item) }}<template v-if="isMobile && item.customer_name"> · {{ item.customer_name }}</template>
            </span>
          </span>
        </span>
      </template>
      <template #cell-customer="{ item }">
        <span class="truncate text-base text-ink-gray-8" dir="auto" :title="item.customer_name">{{ item.customer_name ?? '—' }}</span>
      </template>
      <template #cell-value="{ item }">
        <span class="text-base tabular-nums text-ink-gray-8">{{ fullMoney(item.value) }}</span>
      </template>
      <template #cell-balance="{ item }">
        <span class="flex min-w-0 flex-col items-end gap-1.5 lg:flex-row lg:items-center lg:gap-4">
          <NeoMeter class="w-20 max-lg:hidden" :share="cardShare(item)" />
          <span class="whitespace-nowrap text-end text-base-semibold tabular-nums text-ink-gray-9 lg:min-w-24">{{ fullMoney(item.balance) }}</span>
          <span v-if="isMobile" class="neo-pill" :class="`neo-pill--${cardState(item.state).pill}`">{{ cardState(item.state).label }}</span>
        </span>
      </template>
      <template #cell-valid_upto="{ item }">
        <span class="truncate text-base tabular-nums text-ink-gray-8">{{ item.valid_upto ? longDate(item.valid_upto) : __('No end', null, 'A gift card') }}</span>
      </template>
      <template #cell-state="{ item }">
        <span class="neo-pill" :class="`neo-pill--${cardState(item.state).pill}`">{{ cardState(item.state).label }}</span>
      </template>

      <template #empty-actions>
        <Button variant="subtle" theme="gray" :label="__('Create a card')" @click="isCreating = true" />
      </template>
    </ResourceList>
  </PageBody>

  <GiftCardDrawer v-if="openedCard" :key="openedCard" :card-ref="openedCard" :open="true" @update:open="closeCard" />
  <NewGiftCardDrawer v-if="isCreating" v-model:open="isCreating" @created="openCard" />
  <ImportGiftCardsDialog v-if="isImporting" v-model:open="isImporting" />
</template>
