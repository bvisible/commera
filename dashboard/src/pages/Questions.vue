<!-- //// Neoffice — added file (no upstream equivalent).
     Online store → Questions: what visitors ask about the products. They are the messages of the site, so the ERP lists the
     same ones. The switch shows a question with its answer on the page of its product, without the person's name. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Avatar, Switch, toast } from 'frappe-ui'
import { ListCell, ListRow } from 'frappe-ui/list'
import AppPageHeader from '../components/AppPageHeader.vue'
import PageBody from '../components/PageBody.vue'
import Thumb from '../components/Thumb.vue'
import ResourceList from '../components/list/ResourceList.vue'
import QuestionDrawer from '../components/questions/QuestionDrawer.vue'
import { useAdminAction } from '../data/api'
import { errorMessage } from '../data/errors'
import { initialOf, shortDate } from '../data/format'
import { __ } from '../data/translation'
import { useResourceList } from '../data/useResourceList'
import { ia } from '../ia/store'
import { labelTabs } from '../utils/listHelpers'
import { createWriteQueue } from '../utils/sequence'

const TABS = [
  { label: __('To answer', null, 'Views of the questions'), value: 'to_answer', counted: true },
  { label: __('Answered', null, 'Views of the questions'), value: 'answered', counted: true },
]
// Written by a script, by all appearances: the view is there only while something is in it.
const HELD_TAB = { label: __('Held back', null, 'Views of the questions'), value: 'held', counted: true }

const EMPTY_TABS = {
  answered: { title: __('No question answered yet'), description: __('Your answers are kept here with their question.') },
  held: { title: __('Nothing held back'), description: __('What looks written by a script waits here.') },
}
const SORT_CHOICES = [
  { key: 'date', direction: 'desc', label: __('Newest') },
  { key: 'date', direction: 'asc', label: __('Oldest') },
]
const FILTER_FIELDS = [
  { fieldname: 'on_product_page', label: __('On the page'), fieldtype: 'Check' },
  { fieldname: 'creation', label: __('Received', null, 'Date a question was received'), fieldtype: 'Date' },
]
// A phone keeps the question and its switch, as for the reviews.
const columns = [
  { key: 'question', label: __('Question'), width: { base: 'minmax(0,1fr)', sm: 'minmax(16rem,1fr)' } },
  { key: 'product', label: __('Product'), width: '10rem', hideBelow: 'md' },
  { key: 'person', label: __('From', null, 'The person who asked'), width: '10rem', hideBelow: 'lg' },
  { key: 'received', label: __('Received', null, 'Date a question was received'), width: '7rem', hideBelow: 'sm', sortKey: 'date' },
  { key: 'shown', label: __('On the page'), width: { base: 'auto', sm: '6.5rem' }, align: 'end' },
]

const list = useResourceList({
  endpoint: 'questions.get_questions',
  rowsKey: 'questions',
  rowKey: 'name',
  tabs: [...TABS, HELD_TAB],
  defaultTab: 'to_answer',
  emptyTabs: EMPTY_TABS,
  emptyMessages: { searchAll: () => __('No question matches that search') },
  defaultSort: { key: 'date', direction: 'desc' },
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
const tabCounts = computed(() => list.request.data?.tab_counts)
const tabs = computed(() => {
  const hasHeld = tabCounts.value?.held || list.tab.value === 'held'
  return labelTabs(hasHeld ? [...TABS, HELD_TAB] : TABS, tabCounts.value, list.empty.value.isSearched)
})
const viewList = { ...list, tabs }

// The window of a question lives in the address, as a gift card's does: Back closes it, the bell's link opens it.
const route = useRoute()
const router = useRouter()
const opened = computed(() => String(route.query.question ?? ''))
const questionRoute = (item) => ({ query: { ...route.query, question: item.name } })
function close() {
  const { question: _, ...query } = route.query
  router.replace({ query })
}

const showAction = useAdminAction('questions.set_on_product_page', { quiet: true })
// Switches on different rows share one request, so their writes wait their turn: a second one would abort the first.
const queueWrite = createWriteQueue()
const flipped = reactive({})
const pending = ref('')
watch(
  () => list.request.data,
  () => Object.keys(flipped).forEach((name) => delete flipped[name]),
)
const isShown = (item) => flipped[item.name] ?? item.on_product_page
async function toggleShown(item) {
  const shown = !isShown(item)
  flipped[item.name] = shown
  pending.value = item.name
  try {
    await queueWrite(() => showAction.submit({ name: item.name, shown: shown ? 1 : 0 }))
  } catch (error) {
    flipped[item.name] = !shown
    toast.error(errorMessage(error))
  } finally {
    if (pending.value === item.name) pending.value = ''
  }
}
</script>

<template>
  <AppPageHeader :title="__('Questions')" />

  <PageBody>
    <ResourceList
      :list="viewList"
      :columns="columns"
      :row-route="questionRoute"
      :row-height="Math.max(ia.density, 60)"
      list-class="sm:min-w-[38rem] lg:min-w-[52rem]"
      :search-placeholder="__('Search questions')"
      filter-doctype="Website Message"
      :sort-choices="SORT_CHOICES"
      empty-icon="lucide-message-circle"
      :empty-title="__('No question to answer')"
      :empty-description="__('What visitors ask on the page of a product lands here, and in the messages of the site.')"
    >
      <template #row="{ item, keyboardRow }">
        <ListRow
          :value="item.name"
          class="relative cursor-pointer transition-colors duration-150 active:bg-surface-gray-2 sm:rounded-5 sm:hover:bg-surface-gray-1"
          :data-keyboard-row="keyboardRow"
        >
          <ListCell>
            <div class="flex min-w-0 items-center gap-3">
              <Thumb :image="item.product?.image" :name="item.product?.title ?? item.headline" size="h-11 w-9" />
              <div class="min-w-0">
                <RouterLink
                  :to="questionRoute(item)"
                  class="block truncate text-start text-base-medium text-ink-gray-8 focus-visible:outline-none after:absolute after:inset-0 after:z-0 focus-visible:after:outline focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-ink-gray-8 sm:after:rounded-5"
                  dir="auto"
                  :title="item.headline"
                >
                  {{ item.headline }}
                </RouterLink>
                <p v-if="item.text" class="m-0 truncate text-sm text-ink-gray-6" dir="auto">{{ item.text }}</p>
              </div>
            </div>
          </ListCell>
          <ListCell class="max-md:hidden">
            <span class="truncate text-base text-ink-gray-7" dir="auto" :title="item.product?.title">{{ item.product?.title ?? '—' }}</span>
          </ListCell>
          <ListCell class="max-lg:hidden">
            <div class="flex min-w-0 items-center gap-2">
              <Avatar :label="item.person" size="sm">
                <span class="flex size-full items-center justify-center">{{ initialOf(item.person) }}</span>
              </Avatar>
              <span class="truncate text-base text-ink-gray-7" dir="auto" :title="item.person">{{ item.person }}</span>
            </div>
          </ListCell>
          <ListCell class="max-sm:hidden">
            <time class="text-sm tabular-nums text-ink-gray-6" :datetime="item.creation">{{ shortDate(item.creation) }}</time>
          </ListCell>
          <ListCell class="relative z-10 justify-end">
            <span :title="item.can_publish ? undefined : __('Answer the question first: the page shows both.')">
              <Switch
                :model-value="isShown(item)"
                :disabled="!item.can_publish || pending === item.name"
                :aria-label="__('Show the question and its answer on the page of the product')"
                @update:model-value="toggleShown(item)"
              />
            </span>
          </ListCell>
        </ListRow>
      </template>
    </ResourceList>
  </PageBody>

  <QuestionDrawer v-if="opened" :key="opened" :name="opened" :open="true" @changed="list.reload()" @update:open="close" />
</template>
