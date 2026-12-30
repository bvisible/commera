//// Neoffice — added file (no upstream equivalent). The papers slipped into a parcel: the packing slip, the return sheet and its
//// label (PackagePrint.vue, PackageReturnLabel.vue), and the parcel that comes back by that label (ReturnedParcelCard.vue).
import { inject, provide, watch } from 'vue'
import { toast } from 'frappe-ui'
import { trySubmit, useAdminAction } from '../../data/api'
import { __ } from '../../data/translation'
import { orderRoute } from '../../ia/routes'
import { papersUrl, readParcelNumber, receivedAlready } from './parcelPapers'

const LABELS_AT_ONCE = 3 // Swiss Post may take half a minute to say nothing, and a request has two
const MOST_PARCELS = 100 // commera/api/admin/return_sheets.py
const PAPERS = Symbol('the papers of the parcels')
export const useParcelPapers = () => inject(PAPERS, null)

/** Prints the slip, the sheet or both of these parcels, in a tab opened by the click itself: a browser blocks a window opened
 *  after an answer. The label of each sheet is asked first; one refused is said, and its sheet bears the address. */
export function usePapersPrinter() {
  const prepare = useAdminAction('return_sheets.prepare_sheets')

  async function print(parcels, papers = 'both') {
    if (parcels.length > MOST_PARCELS) return void toast.error(__('Choose between 1 and {0} parcels.', [MOST_PARCELS]))
    const tab = window.open('', '_blank')
    if (tab) tab.opener = null
    const refusals = []
    // A few at a time: Swiss Post takes a second or more for each label, and those made are kept whatever comes next.
    for (let at = 0; papers !== 'slip' && at < parcels.length; at += LABELS_AT_ONCE) {
      const some = parcels.slice(at, at + LABELS_AT_ONCE)
      if (!(await trySubmit(prepare, { delivery_notes: JSON.stringify(some) }))) return void tab?.close()
      refusals.push(...(prepare.data?.refusals ?? []))
    }
    if (refusals.length) {
      toast.warning(__('No label on the return sheet, your address instead. {0}', [refusals.join(' ')]), { duration: 12000 })
    }
    const url = papersUrl(parcels, papers)
    if (tab) tab.location.replace(url)
    else window.location.assign(url)
  }

  return { print, prepare }
}

/** For the page of an order. A label number in its address is a parcel in the merchant's hands: it is written once, and the
 *  address forgets it. */
export function useReturnSheet({ order, route, router, reload }) {
  const { print, prepare } = usePapersPrinter()
  const note = useAdminAction('return_sheets.note_parcel_back')
  const forget = useAdminAction('return_sheets.forget_parcel_back')

  provide(PAPERS, {
    isOn: () => Boolean(order.value?.return_sheet),
    isBusy: () => prepare.loading,
    labelOf: (parcel) => order.value?.return_labels?.[parcel] ?? null,
    async print(parcel, papers) {
      await print([parcel], papers)
      if (papers !== 'slip') await reload()
    },
  })

  async function forgetParcel(parcel, name = route.params.id) {
    if (await trySubmit(forget, { sales_order: name, delivery_note: parcel })) await reload()
  }

  async function noteParcel(name, number, again = 0) {
    if (!(await trySubmit(note, { sales_order: name, number, again }))) return
    const said = receivedAlready(note.data, () => noteParcel(name, number, 1))
    if (said) return void toast.info(...said)
    const parcel = note.data?.delivery_note
    if (!parcel) return
    toast.success(__('Parcel back: it waits to be received.'), {
      duration: 8000,
      action: { label: __('Undo'), onClick: () => forgetParcel(parcel, name) },
    })
    await reload()
  }

  watch(
    () => route.query.parcel,
    async (typed) => {
      const number = readParcelNumber(typed)
      if (!typed) return
      const name = route.params.id
      router.replace(orderRoute(name))
      if (number) await noteParcel(name, number)
    },
    { immediate: true },
  )

  return { forgetParcel }
}
