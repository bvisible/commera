//// Neoffice — added file (no upstream equivalent).
// The two blocks of the Analytics pages: the best sellers (Website revenue) and the carts (Storefront report).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { findNode, loadComponent, mount } from '../helpers/mountVue.js'
import { hasValues, reportParams } from '../../src/data/analytics.js'
import { changeSince } from '../../src/data/neoAnalytics.js'
import { contentsOf } from '../../src/components/neo/cartText.js'

const box = (tag) => ({
  inheritAttrs: false,
  render() { return Vue.h(tag, this.$attrs, this.$slots.default?.()) },
})
const rowsOf = {
  props: ['items'],
  render() { return Vue.h('rows', this.items.map((item) => this.$slots.default({ item }))) },
}
const settle = async () => { await Promise.resolve(); await Vue.nextTick() }
const textOf = (node) => node.text + node.children.map(textOf).join('')
const __ = (text, values = []) => text.replace(/\{(\d+)\}/g, (_match, index) => values?.[index])

function open(name, data, props, phone = false, error = null) {
  const asked = []
  const request = Vue.reactive({ data, loading: false, error, reload: () => asked.push('again') })
  const useAdminRead = (path, { params }) => {
    Vue.watchEffect(() => asked.push({ path, ...params() }))
    return request
  }
  const Component = loadComponent(`components/neo/${name}`, {
    Button: { props: ['label'], render() { return Vue.h('button', this.$attrs, this.label) } },
    TabButtons: { props: ['modelValue'], render() { return Vue.h('tabs', this.$attrs) } },
    Skeleton: box('skeleton'), BarChart: box('chart'),
    List: box('list'), ListCell: box('cell'), ListHeader: box('header'), ListHeaderCell: box('head'),
    ListRow: box('row'), ListRows: rowsOf, ListSkeleton: box('skeleton'),
    EmptyState: { props: ['title', 'description'], render() { return Vue.h('empty', [this.title, this.description, this.$slots.default?.()]) } },
    Thumb: box('thumb'), ShopFilter: box('shops'),
    ia: { density: 44 }, severalShops: Vue.ref(false), useIsMobile: () => Vue.ref(phone),
    useAdminRead, reportParams, changeSince, hasValues, contentsOf, __, errorMessage: (error) => error.message,
    count: String, money: (amount) => `CHF ${amount}`, shortDate: String, productRoute: (product) => `/products/${product}`,
  })
  const state = Vue.reactive(props)
  const view = mount({ render: () => Vue.h(Component, { ...state }) })
  const find = (type) => findNode(view.root, (node) => node.type === type)
  return { ...view, state, asked, find, text: () => textOf(view.root) }
}

const sold = (product, values = {}) => ({
  product, title: product, image: null, has_page: true,
  units: { value: 3, previous: 0 }, revenue: { value: 90, previous: 100 }, ...values,
})

test('the best sellers open on the amount, five of them, and unfold', async () => {
  const view = open('BestSellers', { total: 38, products: [sold('Board')] }, { range: 'Last 7 days', shop: '' })
  assert.deepEqual(view.asked.at(-1), { path: 'shop_reports.get_best_sellers', days: 7, sort_by: 'revenue', limit: 5 })
  assert.match(view.text(), /−10%/)

  assert.equal(textOf(view.find('button')), 'See the 38 products sold')
  view.find('button').props.onClick()
  await settle()
  assert.equal(view.asked.at(-1).limit, 100)
  assert.equal(view.find('button'), undefined)
  view.unmount()
})

test('by quantity the change is the one of the units, and a product new in the period has none', async () => {
  const view = open('BestSellers', { total: 1, products: [sold('Board')] }, { range: 'Last 7 days', shop: '' })
  view.find('tabs').props['onUpdate:modelValue']('units')
  await settle()
  assert.equal(view.asked.at(-1).sort_by, 'units')
  assert.match(view.text(), /—/)
  assert.doesNotMatch(view.text(), /%/)
  view.unmount()
})

test('another shop or another range starts again from the short list', async () => {
  const view = open('BestSellers', { total: 38, products: [sold('Board')] }, { range: 'Last 7 days', shop: '' })
  view.find('button').props.onClick()
  await settle()
  view.state.shop = 'Trade'
  await settle()
  assert.equal(view.asked.at(-1).website_profile, 'Trade')
  assert.equal(view.asked.at(-1).limit, 5)
  view.unmount()
})

test('a product the merchant cannot open has no link', () => {
  const view = open('BestSellers', { total: 1, products: [sold('Freight', { has_page: false })] }, { range: 'Last 7 days', shop: '' })
  assert.equal(view.find('row').props.route, undefined)
  view.unmount()
})

const carts = {
  created: { count: 4, amount: 400 },
  ordered: { count: 3, amount: 300 },
  left: { count: 1, amount: 100 },
  series: [{ month: '2026-12', label: 'Dec', ordered: 3, left: 1 }],
  biggest_left: [
    { buyer: null, items: [{ title: 'Glass', qty: 12 }, { title: 'Carafe', qty: 1 }], more: 2, last_activity_on: '2026-12-22', amount: 100 },
  ],
}

test('the carts say their share, and a cart without an account is a visitor’s', () => {
  const view = open('CartReport', carts, { range: 'Last 7 days' })
  const text = view.text()
  assert.match(text, /CHF 300 · 75% of the carts/)
  assert.match(text, /CHF 100 · 25%/)
  assert.match(text, /Visitor/)
  assert.match(text, /12 × Glass, Carafe and 2 more/)
  assert.equal(view.find('shops'), undefined)
  view.unmount()
})

test('a period without a cart says so, and no share is worked out of nothing', () => {
  const none = { count: 0, amount: 0 }
  const view = open('CartReport', { created: none, ordered: none, left: none, series: [{ ordered: 0, left: 0 }], biggest_left: [] }, { range: 'Last 7 days' })
  assert.match(view.text(), /No cart in this period/)
  assert.doesNotMatch(view.text(), /%|NaN|Infinity/)
  assert.equal(view.find('chart'), undefined)
  view.unmount()
})

test('on a phone what the narrow table leaves out is under the name and under the amount', () => {
  const sales = open('BestSellers', { total: 1, products: [sold('Board')] }, { range: 'Last 7 days', shop: '' }, true)
  assert.match(sales.text(), /3 units/)
  assert.match(sales.text(), /−10%/)
  sales.unmount()
  const view = open('CartReport', carts, { range: 'Last 7 days' }, true)
  assert.match(view.text(), /12 × Glass, Carafe and 2 more/)
  assert.match(view.text(), /2026-12-22/)
  view.unmount()
})

test('a read that failed says so and is tried again: never an empty period nor zeros', () => {
  for (const [name, said] of [['BestSellers', 'The best sellers could not be loaded'], ['CartReport', 'The carts could not be loaded']]) {
    const view = open(name, null, { range: 'Last 7 days', shop: '' }, false, new Error('No network'))
    assert.match(view.text(), new RegExp(`${said}No network`))
    assert.doesNotMatch(view.text(), /in this period|CHF/)
    assert.equal(view.find('chart') ?? view.find('list'), undefined)
    view.find('button').props.onClick()
    assert.equal(view.asked.at(-1), 'again')
    view.unmount()
  }
})
