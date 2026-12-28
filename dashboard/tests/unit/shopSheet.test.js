//// Neoffice — added file (no upstream equivalent)
// The sheet of a shop stays open behind the other settings: what they changed is on it when the merchant comes back.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

const { h, nextTick, reactive, ref } = Vue

const SHOP = {
  name: 'Boutique', title: 'Boutique', domain: 'shop.test', is_main: false, audience: 'everyone', groups: [],
  price_list: '', price_label: '', hide_prices: false, catalogue: 'all', products: 0, state: 'open', closed: null, last_message: '',
  domain_state: 'ok', https: true, new_account_group: '', login_required: false, buying: 'quote',
  quote_requests: 'everyone', store_wide: [], home_page: '', home_page_title: '', languages: [], language_codes: [],
  card: { resellers: 0, products_on_sale: 0, orders_this_month: 0, month: '2026-12' }, view_url: '',
}
const words = (text, values) => (values ?? []).reduce((said, value, place) => said.replace(`{${place}}`, value), text)

// The choice of a row, as buttons one can press; the window that closes a shop, as what it says when it is open.
const choice = {
  props: ['options', 'modelValue'],
  emits: ['update:modelValue'],
  render() {
    return h('div', this.options.map(({ label, value }) => h('option', { onClick: () => this.$emit('update:modelValue', value) }, label)))
  },
}
// A list one picks in, told apart by its name: what it shows, and the choices it offers.
const picker = {
  props: ['options', 'modelValue'],
  emits: ['update:modelValue'],
  render() { return h('picker', { shown: this.modelValue, offers: this.options, pick: (value) => this.$emit('update:modelValue', value) }) },
}
const door = { props: ['open', 'closure'], render() { return h('div', this.open ? 'the window is open' : '') } }

function openSheet(server) {
  const reads = []
  const calls = []
  const request = reactive({ data: null, error: null, loading: false, reload })
  async function reload() {
    reads.push(server.quote_requests)
    const answer = { ...server }
    await null
    request.data = answer
  }
  const nothing = () => {}
  const ShopSheet = loadComponent('components/neo/ShopSheet', {
    Button: shell, CloseShopDialog: door, Combobox: picker, Select: shell, SettingsBody: shell, SettingsHeader: shell,
    Skeleton: shell, Switch: shell, TabButtons: choice, TextInput: shell, NeoTagPicker: shell,
    toast: { error: nothing }, useAdminRead: () => (reload(), request),
    errorMessage: String, count: String, monthName: () => 'December', shopsPage: ref({ shops: [] }),
    callClosure: async (method, params) => (calls.push([method, params]), (server.closed = null), { data: {}, error: null }),
    describeClosing: () => 'closed until you open it', isClosedByItsSite: (closed) => closed?.by === 'site_offline',
    callShops: async (method, params) => (calls.push([method, params]), { data: null, error: null }), canVisitShop: () => false, shopState: () => ({ label: '', tone: '' }),
    domainStateOf: () => 'ok', servesThisPage: () => true, __: words, askConfirm: nothing, useEscapeBack: nothing,
  })
  const active = ref(true)
  const view = mount({ render: () => h(ShopSheet, { shop: SHOP.name, active: active.value, choices: null }) })
  const press = (label) => findNode(view.root, (node) => node.type === 'option' && node.text === label).props.onClick()
  const pickerOf = (name) => findNode(view.root, (node) => node.type === 'picker' && node.props['aria-label'] === name).props
  return { active, calls, pickerOf, press, reads, says: (text) => Boolean(findNode(view.root, (node) => node.text.includes(text))) }
}
async function settle() {
  for (let turn = 0; turn < 5; turn++) await nextTick()
}

test('back from another page of the settings, the sheet says what was changed there', async () => {
  const server = { ...SHOP }
  const sheet = openSheet(server)
  await settle()
  assert.ok(sheet.says('the cart leaves as a request'))

  sheet.active.value = false
  await nextTick()
  server.quote_requests = 'nobody'
  sheet.active.value = true
  await settle()

  assert.deepEqual(sheet.reads, ['everyone', 'nobody'])
  assert.ok(sheet.says('nobody can order here'))
  assert.ok(!sheet.says('the cart leaves as a request'))
})

test('« Closed » asks what the visitors read before anything is written, « Open » opens at once', async () => {
  const server = { ...SHOP }
  const sheet = openSheet(server)
  await settle()
  sheet.press('Closed')
  await settle()
  assert.ok(sheet.says('the window is open'))
  assert.deepEqual(sheet.calls, [])

  server.closed = { by: 'shop', message: '', ends: null }
  const closed = openSheet(server)
  await settle()
  assert.ok(closed.says('closed until you open it'))
  closed.press('Open')
  await settle()
  await settle()
  assert.deepEqual(closed.calls, [['open_shop', { shop: 'Boutique' }]])
  assert.ok(!closed.says('closed until you open it'))
})

test('the home page says which one the address opens, and the website\'s is offered where it has one', async () => {
  const website = { title: 'Welcome', route: 'welcome' }
  for (const [answer, shown, offered] of [
    [{ home: 'shop', website_home: null }, "The shop's home page", ["The shop's home page"]],
    [{ home: 'website', website_home: website }, "The website's home page", ["The website's home page", "The shop's home page"]],
    [{ home: 'shop', website_home: website }, "The shop's home page", ["The website's home page", "The shop's home page"]],
    [{ home: 'page', home_page: 'page-1', home_page_title: 'Winter', website_home: website }, 'Winter',
      ["The website's home page", "The shop's home page", 'Winter']],
  ]) {
    const sheet = openSheet({ ...SHOP, ...answer })
    await settle()
    const { offers, shown: value } = sheet.pickerOf('Home page')
    assert.deepEqual(offers.map(({ label }) => label), offered)
    assert.equal(offers.find((offer) => offer.value === value)?.label, shown)
  }
})

test('each home page is saved as what it is', async () => {
  const sheet = openSheet({ ...SHOP, home: 'page', home_page: 'page-1', website_home: { title: 'Welcome', route: 'welcome' } })
  await settle()
  for (const [place, sent] of [[0, { home: 'website' }], [1, { home: 'shop' }], [2, { home_page: 'page-1' }]]) {
    const { offers, pick } = sheet.pickerOf('Home page')
    pick(offers[place].value)
    await settle()
    assert.deepEqual(sheet.calls.at(-1), ['save_shop', { shop: 'Boutique', values: JSON.stringify(sent) }])
  }
})
