import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { findNode, loadComponent, mount } from '../helpers/mountVue.js'

const __ = (text, args = []) => text.replace(/\{(\d+)\}/g, (_, index) => args[index])
const slots = { render() { return Vue.h('div', [this.$slots['bulk-actions']?.(), this.$slots.default?.()]) } }
const empty = { render: () => null }

function mountOrders(selected, sent = []) { //// Neoffice — sent: what each order is asked
  const list = {
    request: { reload: () => {} },
    rows: Vue.ref([{ name: 'PICKUP', is_store_pickup: true }, { name: 'DELIVERY', is_store_pickup: false }]),
    selection: Vue.ref(selected),
    tab: Vue.ref('to_ship'),
    stage: Vue.ref(null),
    listView: Vue.ref(0),
    endSelecting: () => {},
    empty: Vue.ref({}),
  }
  const Orders = loadComponent('pages/Orders', {
    usePageQuery: () => Vue.ref(false),
    Button: { props: ['label'], render() { return Vue.h('button', { label: this.label, press: this.$attrs.onClick }) } }, //// Neoffice — press
    toast: {},
    AppPageHeader: empty,
    PageBody: slots,
    ResourceList: slots,
    StatusBadge: empty,
    OrderPaymentStatus: empty,
    SORT_CHOICES: [],
    useAdminAction: (method) => ({ submit: ({ sales_order }) => sent.push([method, sales_order]) }), //// Neoffice — see sent
    useResourceList: () => list,
    printUrl: () => '',
    moneyIn: String,
    shortDate: String,
    __,
    useBulkAction: () => ({ running: Vue.ref(null), run: (_label, names, write) => names.forEach(write) }), //// Neoffice — see sent
    ia: {},
    orderRoute: () => '',
    //// Neoffice — what our own lines of the page read
    ResponsiveButton: empty,
    OrderStateBadge: empty,
    OrderExportDialog: empty,
    NeoCartList: empty,
    narrowOrders: () => ({}),
    useOrderExport: () => ({ isExporting: Vue.ref(false), exportView: Vue.ref({}), exportNarrowed: Vue.ref(false) }),
    foundOrderRoute: () => '',
    usePapersPrinter: () => ({ print: () => {} }),
    canPublish: true,
    count: String,
    declareSelection: () => {},
    ////
  })
  return mount(Orders)
}

for (const [selected, label] of [
  [['DELIVERY'], 'Mark as shipped'],
  [['PICKUP'], 'Mark as ready'], //// Neoffice — our own button
  [['PICKUP', 'DELIVERY'], 'Mark as shipped or ready'],
]) {
  test(`the bulk action for ${selected.join(' and ')} says "${label}"`, () => {
    const view = mountOrders(selected)
    assert.ok(findNode(view.root, (node) => node.type === 'button' && node.props.label === label))
    view.unmount()
  })
}

//// Neoffice — an order collected in store is never shipped: the server refuses it, our own method sets it aside.
test('a mixed selection ships one order and makes the other ready', () => {
  const sent = []
  const view = mountOrders(['PICKUP', 'DELIVERY'], sent)
  findNode(view.root, (node) => node.type === 'button' && node.props.label === 'Mark as shipped or ready').props.press()
  assert.deepEqual(sent, [
    ['neo_pickup.mark_pickup_ready', 'PICKUP'],
    ['orders.fulfil_order', 'DELIVERY'],
  ])
  view.unmount()
})
