//// Neoffice — added file (no upstream equivalent): the tab of a record's page, kept in its address (`?tab=stock`) so a reload
//// or a link opens the same one. It replaces the entry in the history: Back leaves the record, not the tab.
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

export function useRecordTab(tabs) {
  const route = useRoute()
  const router = useRouter()
  const first = () => tabs.value[0]?.id
  return computed({
    get: () => (tabs.value.some((tab) => tab.id === route.query.tab) ? route.query.tab : first()),
    set: (id) => router.replace({ query: { ...route.query, tab: id === first() ? undefined : id }, hash: route.hash }),
  })
}
