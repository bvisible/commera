//// Neoffice — added file (no upstream equivalent)
// The sheet of a shop stays open behind the other settings: what they changed is on it when the merchant comes back.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

const { h, nextTick, reactive, ref } = Vue

const SHOP = {
  name: 'Boutique', title: 'Boutique', domain: 'shop.test', is_main: false, audience: 'everyone', groups: [],
  price_list: '', price_label: '', hide_prices: false, catalogue: 'all', products: 0, state: 'online',
  domain_state: 'ok', https: true, new_account_group: '', login_required: false, buying: 'quote',
  quote_requests: 'everyone', store_wide: [], home_page: '', home_page_title: '', languages: [], language_codes: [],
  maintenance: { on: false, message: '', ends: '' }, card: { resellers: 0, products_on_sale: 0, orders_this_month: 0, month: '2026-12' }, view_url: '',
}
const words = (text, values) => (values ?? []).reduce((said, value, place) => said.replace(`{${place}}`, value), text)

function openSheet(server) {
  const reads = []
  const request = reactive({ data: null, error: null, loading: false, reload })
  async function reload() {
    reads.push(server.quote_requests)
    const answer = { ...server }
    await null
    request.data = answer
  }
  const nothing = () => {}
  const ShopSheet = loadComponent('components/neo/ShopSheet', {
    Button: shell, Combobox: shell, DateTimePicker: shell, Select: shell, SettingsBody: shell, SettingsHeader: shell,
    Skeleton: shell, Switch: shell, TabButtons: shell, Textarea: shell, TextInput: shell, NeoTagPicker: shell,
    dayjs: () => ({ isValid: () => false, format: () => '' }), toast: { error: nothing }, useAdminRead: () => (reload(), request),
    bootValue: () => '', language: 'en', errorMessage: String, count: String, monthName: () => 'December', DAY_FORMAT: '',
    callShops: async () => ({ data: null, error: null }), canVisitShop: () => false, shopState: () => ({ label: '', tone: '' }),
    domainStateOf: () => 'ok', servesThisPage: () => true, __: words, askConfirm: nothing, useEscapeBack: nothing,
    timeZoneName: () => '',
  })
  const active = ref(true)
  const view = mount({ render: () => h(ShopSheet, { shop: SHOP.name, active: active.value, choices: null }) })
  return { active, reads, says: (text) => Boolean(findNode(view.root, (node) => node.text.includes(text))) }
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
