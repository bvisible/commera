//// Neoffice — added file (no upstream equivalent)
// The merchant reads what a takeover will not bring over before the click, and is led to what is left to do after it.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as Vue from 'vue'
import { addressOf, collectionChoices, isAnswered } from '../../src/data/collection.js'
import { buildHomeTasks } from '../../src/data/home.js'
import { groupLeftBehind, isLeftBehindOpen, settlingRoute, titleLeftBehind } from '../../src/data/leftBehind.js'
import { sayDuration } from '../../src/data/takeover.js'
import { getBuyerName, isConnected, isOffered, lacksPickupPlace, putInOrder, sharesName } from '../../src/utils/neoPaymentState.js'
import { findNode, loadComponent, mount, shell } from '../helpers/mountVue.js'

const { h, nextTick, reactive, ref } = Vue
const words = (text, values) => (values ?? []).reduce((said, value, place) => said.replace(`{${place}}`, value), text)
const STRIPE = { key: 's', text: 'Stripe stays off until its keys are entered.', to_do: true, tab: 'payments', method: 'stripe', needs_keys: true, can_settle: true }
const PAYPAL = { ...STRIPE, key: 'p', text: 'PayPal stays off until its keys are entered.', method: 'paypal', can_settle: false }
const HOME = { cod_enabled: false, tasks: { products: false, payments: false, shipping: false, brand: false } }
const LOST = { key: 'l', text: 'Braintree has no equivalent here and does not come over.', to_do: false, tab: null, method: null, can_settle: false }

const frame = {
  props: ['actions', 'title', 'open'],
  render() {
    return h('div', [this.title, ...(this.actions ?? []).map((action) => h('action', { ...action }, action.label)), this.$slots.default?.(), this.$slots.rail?.()])
  },
}
const NeoLeftBehind = loadComponent('components/home/NeoLeftBehind', { groupLeftBehind, __: words })
const Select = {
  props: ['label', 'description', 'options', 'modelValue'],
  render() {
    return h('select', { options: this.options, value: this.modelValue, choose: (value) => this.$emit('update:modelValue', value) }, [this.label, this.description])
  },
}
const NeoFreeDeliveries = loadComponent('components/home/NeoFreeDeliveries', { Select, addressOf, collectionChoices, __: words })
const readsIn = (view) => (text) => Boolean(findNode(view.root, (node) => node.text.includes(text)))

function openTakeover(request, takeover, closure, free = []) {
  const asked = []
  const sent = []
  const read = reactive({ data: null, loading: false, error: null, ...request, reload: () => asked.push('takeover.get_left_behind') })
  const deliveries = reactive({ data: null, loading: false, error: null, reload: () => (deliveries.data = free) })
  const reads = { 'takeover.get_left_behind': read, 'takeover.get_free_deliveries': deliveries }
  const NeoTakeover = loadComponent('components/home/NeoTakeover', {
    Button: shell, Dialog: frame, Skeleton: { render: () => h('skeleton') }, toast: {}, NeoFreeDeliveries, NeoLeftBehind, canPublish: true, isAnswered,
    trySubmit: async (action, params) => sent.push(params), useAdminAction: () => ({}), useAdminRead: (method) => reads[method], errorMessage: String, callShops: async () => ({}), siteToAnswerFor: () => null, sayDuration, __: words,
  })
  const view = mount({ render: () => h(NeoTakeover, { takeover: { status: 'waiting', ...takeover }, closure }) })
  findNode(view.root, (node) => node.type === 'button' && findNode(node, (each) => each.text.includes('Bring my shop over'))).props.onClick()
  return {
    asked, read, sent, says: readsIn(view),
    action: () => findNode(view.root, (node) => node.type === 'action'),
    question: (title) => findNode(view.root, (node) => node.type === 'select' && findNode(node, (each) => each.text === title)),
  }
}

test('the window asks what will not come over when it opens, and waits for the answer', async () => {
  const view = openTakeover({ loading: true })
  assert.deepEqual(view.asked, ['takeover.get_left_behind'])
  assert.equal(view.action().props.disabled, true)

  Object.assign(view.read, { loading: false, data: [LOST, STRIPE, PAYPAL] })
  await nextTick()
  assert.equal(view.action().props.disabled, false)
  for (const line of [LOST, STRIPE, PAYPAL]) assert.ok(view.says(line.text))
  assert.ok(view.says('Left for you to do') && view.says('Not brought over'))
  assert.ok(!view.says('Open the settings'), 'nothing is here to settle before the takeover')
})

test('the window says how long it takes, and that the former shop sells meanwhile when it does', () => {
  const large = openTakeover({ data: [] }, { products: 6349, old_shop_serves: true })
  assert.ok(large.says('This takes about 25 minutes.') && large.says('Your former shop keeps selling meanwhile.'))
  const small = openTakeover({ data: [] }, { products: 9, old_shop_serves: false })
  assert.ok(small.says('This takes a few minutes.') && !small.says('keeps selling'))
  const closed = openTakeover({ data: [] }, { products: 9, old_shop_serves: true }, { closed: { by: 'every_shop', ends: null } })
  assert.ok(!closed.says('keeps selling'), 'the merchant closed it')
})

const FREE = [
  { rule: 'R1', title: 'Counter', text: 'Come and get it', places: [{ value: 'Shop - ZZ', label: 'Shop', address: 'Rue du Test 7, 1950 Sion' }], answer: null },
  { rule: 'R2', title: 'Gift', text: '', places: [], answer: '' },
]

test('the takeover waits until the merchant says how the buyers of a free delivery get their order', async () => {
  const view = openTakeover({ data: [] }, {}, {}, FREE)
  await nextTick()
  assert.ok(view.says('Sent, or collected in store?') && view.says('Come and get it'))
  assert.equal(view.action().props.disabled, true, 'nothing is chosen in the place of the merchant')
  assert.equal(view.question('Counter').props.value, null)
  assert.equal(view.question('Gift').props.value, '', 'answered the last time')
  assert.deepEqual(view.question('Counter').props.options.map(({ label }) => label), ['Sent to the buyer', 'Collected in store: Shop'])

  assert.ok(!view.says('Rue du Test 7'))
  view.question('Counter').props.choose('Shop - ZZ')
  await nextTick()
  assert.ok(view.says('Rue du Test 7'), 'the address the buyers will read')
  assert.equal(view.action().props.disabled, false)
  await view.action().props.onClick({ close() {} })
  assert.deepEqual(view.sent, [{ deliveries: { R1: 'Shop - ZZ', R2: '' } }])
})

test('a former shop without a free delivery is asked nothing', async () => {
  const view = openTakeover({ data: [] })
  await nextTick()
  assert.ok(!view.says('Sent, or collected in store?'))
  await view.action().props.onClick({ close() {} })
  assert.deepEqual(view.sent, [{}])
})

test('a read that lasts does not hold the merchant back', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const view = openTakeover({ loading: true })
  assert.equal(view.action().props.disabled, true)
  t.mock.timers.tick(10_000)
  await nextTick()
  assert.equal(view.action().props.disabled, false)
})

test('with nothing to say the window says what it always did, and a failed read does not hold the merchant back', async () => {
  const quiet = openTakeover({ data: [] })
  assert.ok(quiet.says('The products, categories, addresses and settings'))
  assert.ok(!quiet.says('Left for you to do') && !quiet.says('Not brought over'))

  const failed = openTakeover({ error: { message: 'x' } })
  assert.equal(failed.action().props.disabled, false)
  assert.ok(failed.says('could not be read'))
})

test('what the takeover left has its card, which names the first thing to do, and goes with the last one', () => {
  const card = (lines) => buildHomeTasks({ ...HOME, left_behind: lines }, null, 'x').find((task) => task.key === 'left_behind')
  const lost = { key: 'a', text: 'Braintree has no equivalent here.', to_do: false }
  const toDo = { key: 'b', text: 'Stripe stays off until its keys are entered.', to_do: true }

  assert.equal(card([toDo]).description, toDo.text)
  assert.equal(card([lost, toDo]).description, `${toDo.text} There is one more point.`)
  assert.equal(card([lost, toDo, lost]).description, `${toDo.text} There are 2 more points.`)
  assert.equal(card([lost, toDo]).title, 'Finish bringing your shop over')
  assert.equal(card([lost]).title, 'What was not brought over')
  const closed = { key: 'no_place:', text: 'No place takes your buyers.', to_do: true }
  assert.equal(card([closed, toDo]).title, 'Nobody can order in your shop')
  card([lost]).onAction()
  assert.equal(isLeftBehindOpen.value, true)
  assert.equal(card([]), undefined)
})

test('on Home a line leads to its method, and what only the administrator can do says so', async () => {
  const pushed = []
  const Drawer = loadComponent('components/home/NeoLeftBehindDrawer', {
    useRouter: () => ({ push: (route) => pushed.push(route) }), NeoDrawer: frame, NeoLeftBehind, isLeftBehindOpen, settlingRoute, titleLeftBehind, __: words,
  })
  isLeftBehindOpen.value = true
  const view = mount({ render: () => h(Drawer, { lines: [PAYPAL, STRIPE, LOST] }) })
  assert.ok(readsIn(view)('Your administrator does this.'))
  const doors = []
  findNode(view.root, (node) => (node.type === 'button' && doors.push(node), false))
  assert.equal(doors.length, 1)
  doors[0].props.onClick()
  assert.deepEqual(pushed, [{ path: '/settings/payments', query: { method: 'stripe', keys: 1 } }])
  assert.equal(isLeftBehindOpen.value, false)
  assert.deepEqual(settlingRoute({ tab: 'shipping', method: null, needs_keys: false }), { path: '/settings/shipping', query: {} })
})

test('the settings open the window of the method Home names, once, and never a dead one', async () => {
  const drawer = { props: ['open', 'card', 'turningOn'], emits: ['update:open'], render() { return h('drawer', { ...this.$props, shut: () => this.$emit('update:open', false) }) } }
  function openSettings(query, card) {
    const cards = ref([{ slug: 'stripe', label: 'Stripe', available: true, missing: ['private_key'], ...card }])
    const store = { cards, loading: ref(false), loadError: ref(null), loadOnce() {}, load() {}, save: async () => null }
    const Settings = loadComponent('components/settings/NeoPaymentsSettings', {
      useRouter: () => ({ currentRoute: ref({ query }) }), Button: shell, Skeleton: shell, Switch: shell, toast: {}, IntegrationLogo: shell, NeoPaymentDrawer: drawer,
      NeoSettingsPane: shell, loadAllRules() {}, methodRules: {}, __: words, isConnected, isOffered, lacksPickupPlace, getBuyerName, putInOrder, sharesName,
      pickupLocations: { loadOnce() {}, placeCount: ref(null) }, chosenOrder: ref([]), saveOrder() {}, moveOptionRow: (rows) => rows, Draggable: shell,
    })
    const view = mount({ render: () => h(Settings, { store, active: true }) })
    return { cards, drawer: () => findNode(view.root, (node) => node.type === 'drawer').props }
  }
  const keys = openSettings({ method: 'stripe', keys: '1' })
  assert.deepEqual([keys.drawer().open, keys.drawer().turningOn, keys.drawer().card.slug], [true, true, 'stripe'])
  keys.drawer().shut()
  await nextTick()
  keys.cards.value = keys.cards.value.map((card) => ({ ...card, missing: [] }))
  await nextTick()
  assert.equal(keys.drawer().open, false, 'a card read again after a save does not open it again')

  assert.equal(openSettings({ method: 'stripe' }, { missing: [], enabled: true }).drawer().turningOn, false)
  assert.equal(openSettings({ method: 'stripe', keys: '1' }, { read_only: true }).drawer().open, false)
  assert.equal(openSettings({}).drawer().open, false)
})
