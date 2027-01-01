import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  buildHomeTasks,
  describeDomains,
  describePublishWarning,
  describeStoreStatus,
  storeSlug,
} from '../../src/data/home.js'
import { describeTakeover } from '../../src/data/takeover.js' // //// Neoffice

const home = (fields) => ({
  cod_enabled: false,
  tasks: { products: false, payments: false, shipping: false, brand: false },
  ...fields,
})
const keys = (tasks) => tasks.map((task) => task.key)
const find = (tasks, key) => tasks.find((task) => task.key === key)

test('the cards run products, payments, shipping, brand, then domain', () => {
  const tasks = buildHomeTasks(home(), { status: 'none', name: null }, 'shop.frappe.cloud')
  assert.deepEqual(keys(tasks), ['products', 'payments', 'shipping', 'brand', 'domain'])
  assert.equal(find(tasks, 'products').route, undefined)
})

test('off Frappe Cloud there is no domain card', () => {
  assert.deepEqual(keys(buildHomeTasks(home(), null, 'shop.example')), ['products', 'payments', 'shipping', 'brand'])
})

// //// Neoffice — design board 35
test('the Google card says how many products are ready, and is done when all are', () => {
  const card = (readiness) => find(buildHomeTasks(home(), { status: 'none', name: null }, 'x', readiness), 'google')

  const some = card({ total: 48, ready: 34 })
  assert.match(some.description, /^34 products out of 48 are ready\. The other 14 /)
  assert.deepEqual([some.action, some.done], ['See the 14 products', false])
  assert.deepEqual([card({ total: 3, ready: 2 }).action, card({ total: 3, ready: 3 }).done], ['See the product', true])
  assert.equal(card({ total: 0, ready: 0 }), undefined)
  assert.equal(card(null), undefined)
  assert.deepEqual(keys(buildHomeTasks(home(), { status: 'none' }, 'x', { total: 1, ready: 0 })).slice(-2), ['google', 'domain'])
})

// //// Neoffice — what the takeover of the former shop left switched off
test('cash on delivery makes online payments optional', () => {
  const withCod = find(buildHomeTasks(home({ cod_enabled: true }), null, 'shop.example'), 'payments')
  assert.equal(withCod.title, 'Take online payments')
  assert.equal(withCod.required, false)

  const withoutCod = find(buildHomeTasks(home(), null, 'shop.example'), 'payments')
  assert.equal(withoutCod.title, 'Set up payments')
  assert.equal(withoutCod.required, true)
})

test('a task is done when the server says so', () => {
  const tasks = buildHomeTasks(home({ tasks: { products: true, payments: false, shipping: true, brand: false } }), null, 'x')
  assert.deepEqual(tasks.filter((task) => task.done).map((task) => task.key), ['products', 'shipping'])
})

test('the domain card names the site address, then the domain being set up', () => {
  const none = find(buildHomeTasks(home(), { status: 'none', name: null }, 'shop.frappe.cloud'), 'domain')
  assert.equal(none.title, 'Add custom domain')
  assert.match(none.description, /shop\.frappe\.cloud/)
  assert.equal(none.done, false)

  const pending = find(buildHomeTasks(home(), { status: 'pending', name: 'shop.com' }, 'shop.frappe.cloud'), 'domain')
  assert.equal(pending.title, 'Finishing your domain')
  assert.match(pending.description, /shop\.com/)

  const connected = find(buildHomeTasks(home(), { status: 'connected', name: 'shop.com' }, 'shop.frappe.cloud'), 'domain')
  assert.equal(connected.done, true)
})

test('a custom domain is connected only once it is primary and has a certificate', () => {
  const site = { domain: 'shop.frappe.cloud', is_primary: false, is_default: true, tls: true }
  const internal = { domain: 'site.local', is_primary: false, is_default: false, tls: false }
  const custom = (fields) => ({ domain: 'shop.com', is_primary: false, is_default: false, tls: false, ...fields })

  assert.equal(describeDomains(null), null)
  assert.deepEqual(describeDomains({ domains: [{ ...site, is_primary: true }] }), { status: 'none', name: null })
  assert.deepEqual(describeDomains({ domains: [{ ...site, is_primary: true }, internal] }), { status: 'none', name: null })
  assert.deepEqual(describeDomains({ domains: [site, internal, custom()] }), { status: 'pending', name: 'shop.com' })
  assert.deepEqual(describeDomains({ domains: [site, custom()] }), { status: 'pending', name: 'shop.com' })
  assert.deepEqual(describeDomains({ domains: [site, custom({ is_primary: true })] }), { status: 'pending', name: 'shop.com' })
  assert.deepEqual(describeDomains({ domains: [site, custom({ tls: true })] }), { status: 'ready', name: 'shop.com' })
  assert.deepEqual(describeDomains({ domains: [site, custom({ is_primary: true, tls: true })] }), {
    status: 'connected',
    name: 'shop.com',
  })
})

test('the publish warning branches on missing products, missing payments, or both', () => {
  const blockers = buildHomeTasks(home(), null, 'x').filter((task) => task.required)
  const both = describePublishWarning(blockers)
  assert.equal(both.title, 'Publish before you can sell?')
  assert.match(both.message, /no published products and no payment method/)

  const productsOnly = describePublishWarning(blockers.slice(0, 1))
  assert.equal(productsOnly.title, 'Publish an empty store?')
  assert.match(productsOnly.message, /not published any products/)

  const paymentsOnly = describePublishWarning(blockers.slice(1))
  assert.equal(paymentsOnly.title, 'Publish without payments?')
  assert.match(paymentsOnly.message, /not turned on a payment method/)

  assert.equal(describePublishWarning([]), null)
})

test('an unconfigured shipping card stays available without blocking a store that takes COD', () => {
  const store = home({ cod_enabled: true, tasks: { products: true, payments: false, shipping: false, brand: true } })
  const open = buildHomeTasks(store, null, 'shop.example').filter((task) => !task.done)
  assert.equal(find(open, 'shipping').route, '/settings/shipping')
  assert.deepEqual(open.filter((task) => task.required), [])
})

test('the slug keeps letters and digits, and falls back when there is no name', () => {
  assert.equal(storeSlug('Indigo Loom & Co.'), 'indigoloomco')
  assert.equal(storeSlug(''), 'yourstore')
  assert.equal(storeSlug(null), 'yourstore')
})

test('the hero copy follows the store from blocked, to ready, to live', () => {
  assert.equal(describeStoreStatus(false, 2).label, null)
  assert.equal(describeStoreStatus(false, 1).label, null)
  assert.equal(describeStoreStatus(false, 0).label, null)
  assert.equal(describeStoreStatus(false, 0).headline, 'Your store is ready')
  assert.equal(describeStoreStatus(true, 2).headline, 'Your store is live')
  assert.equal(describeStoreStatus(true, 2).label, null)
})

// //// Neoffice — published, then closed for a while
test('a published store says whether it is open, what closes it and when it opens again', () => {
  const says = (closed, shops = []) => describeStoreStatus(true, 0, { closed, shops })
  assert.equal(says(null).headline, 'Your shop is open')
  assert.equal(says({ by: 'shop', ends: null }).headline, 'Your shop is closed')
  assert.match(says({ by: 'shop', ends: null }).subline, /until you open the shop again/)
  assert.match(says({ by: 'every_shop', ends: '2027-01-02 08:00:00' }).subline, /by itself on January 2(, 2027)? at 8:00/)
  assert.equal(says({ by: 'every_shop' }, [{}, {}]).headline, 'Your shops are closed')
  assert.match(says({ by: 'site_offline' }).subline, /website is offline/)
  assert.match(says({ by: 'site_maintenance' }).subline, /website is in maintenance/)
  assert.equal(describeStoreStatus(false, 0, { closed: { by: 'site_offline' } }).headline, 'Your store is ready')
})

// //// Neoffice — the former shop's products are not here yet
test('a shop not brought over says so, and never that it is empty or live', () => {
  const waiting = { products: 9, status: 'waiting', old_shop_serves: true }
  assert.equal(describeTakeover(waiting).headline, 'Your former shop is still open')
  assert.equal(describeTakeover(waiting).subline, 'Its 9 products are not in the new shop yet. Visitors still see the former shop.')
  assert.match(describeTakeover({ ...waiting, old_shop_serves: false }).subline, /closed page/)
  assert.equal(describeTakeover({ ...waiting, status: 'failed' }).headline, 'Your shop was not brought over')
  //// Neoffice — what stopped it: the products it would have opened without, or the server
  const stopped = (reason) => describeTakeover({ ...waiting, status: 'failed', stopped: reason }).subline
  assert.match(stopped({ count: 1526, products: [] }), /^1,526 products could not come over\. .* then try again\.$/)
  assert.match(stopped({ count: 1, products: [] }), /^A product could not come over/)
  assert.match(stopped({ busy: true }), /^The server was too busy to finish\. Visitors see no change/)
  assert.match(stopped({}), /contact support/)
  //// Neoffice — a website said offline whose former shop still sells: its merchant answers for it first
  const offline = { ...waiting, sold_offline: [{ name: 'A', title: 'Main site' }, { name: 'B', title: 'Other' }] }
  assert.equal(describeTakeover(offline).headline, 'Your website is offline and your former shop still sells')
  assert.match(describeTakeover(offline).subline, /^Put Main site online, or close the shop/)
  assert.match(describeTakeover({ ...offline, status: 'failed' }).subline, /Main site/)
  assert.equal(describeTakeover({ ...offline, status: 'running' }).headline, 'Your shop is being brought over')
  //// Neoffice — how long it takes, by the number of articles: 24 min 20 s were measured with 6 349 of them
  const lasts = (products) => describeTakeover({ ...waiting, products, status: 'running' }).subline
  assert.equal(lasts(9), 'This takes a few minutes. You can leave this page.')
  assert.equal(lasts(6349), 'This takes about 25 minutes. You can leave this page.')
  assert.equal(lasts(1300), 'This takes about 10 minutes. You can leave this page.')
  //// Neoffice — the former shop, closed by the same button
  const closed = describeTakeover(waiting, { closed: { by: 'every_shop', ends: null } })
  assert.equal(closed.headline, 'Your former shop is closed')
  assert.match(closed.subline, /^Its 9 products .* Visitors read your message/)
})
