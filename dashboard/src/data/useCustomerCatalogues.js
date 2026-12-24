// //// Neoffice — added file (no upstream equivalent). A customer's catalogues, for their card and for the window it opens.
import { computed, ref } from 'vue'
import { toast } from 'frappe-ui'
import { useAdminAction } from './api'
import { count } from './format'
import { __ } from './translation'
import { askConfirm } from '../utils/confirmDialog'

export const sayCatalogues = (number) => (number === 1 ? __('1 catalogue') : __('{0} catalogues', [count(number)]))
export const sayFeeds = (number) => (number === 1 ? __('1 feed') : __('{0} feeds', [count(number)]))

/** Give, cut and give back. `access()` is what the server last said, `changed(answer)` receives what it says now. */
export function useCustomerCatalogues({ customer, name, access, changed }) {
  const actions = {
    give: useAdminAction('reseller_catalogues.give_customer_catalogues'),
    cut: useAdminAction('reseller_catalogues.cut_customer_catalogues'),
    restore: useAdminAction('reseller_catalogues.restore_customer_catalogues'),
  }
  const busy = ref('')

  async function run(key, done) {
    busy.value = key
    try {
      const answer = await actions[key].submit({ customer })
      if (!answer) return false
      changed(answer)
      toast.success(done)
      return true
    } catch {
      // useAdminAction has already said why.
      return false
    } finally {
      busy.value = ''
    }
  }

  // What stops at once is counted in the question: a link or a feed somebody reads today.
  const stops = computed(() => {
    const { links = 0, feeds = 0 } = access() ?? {}
    const open = links === 1 ? __('Their open link') : __('Their {0} open links', [count(links)])
    const read = feeds === 1 ? __('Their feed') : __('Their {0} feeds', [count(feeds)])
    if (links && feeds) return feeds === 1 ? __('{0} and their feed stop at once.', [open]) : __('{0} and their {1} feeds stop at once.', [open, count(feeds)])
    if (links) return links === 1 ? __('{0} stops at once.', [open]) : __('{0} stop at once.', [open])
    if (feeds) return feeds === 1 ? __('{0} stops at once.', [read]) : __('{0} stop at once.', [read])
    return __('They cannot make any more.')
  })

  async function cut() {
    const confirmed = await askConfirm({
      title: __('Cut off the catalogues of {0}?', [name]),
      message: [
        stops.value,
        __('Their catalogues are kept. The files already downloaded stay with them. Their account and their orders do not change.'),
      ].join(' '),
      confirmLabel: __('Cut the access'),
      cancelLabel: __('Cancel'),
    })
    return confirmed && run('cut', __('Access cut'))
  }

  return {
    busy,
    cut,
    give: () => run('give', __('Access given')),
    restore: () => run('restore', __('Access given back')),
  }
}
