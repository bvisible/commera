//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { sayWebsiteCustomers } from '../../src/components/neo/websiteCustomers.js'

test('the customers list names its requests, its orders and the filter by group, and leaves the rest as it is', () => {
  const tabs = [{ label: 'All', value: 'all' }, { label: 'Wholesale requests', value: 'b2b_pending', counted: true }]
  const emptyTabs = { repeat: { title: 'No repeat customers yet' }, no_orders: { title: 'T', description: 'old' }, b2b_pending: {} }
  const filterFields = [{ fieldname: 'city', label: 'City' }, { fieldname: 'orders', label: 'Orders' }]

  sayWebsiteCustomers(tabs, emptyTabs, filterFields)

  assert.deepEqual(tabs, [
    { label: 'All', value: 'all' },
    { label: 'Business account requests', value: 'b2b_pending', counted: true },
  ])
  assert.deepEqual(emptyTabs.repeat, { title: 'No repeat customers yet' })
  assert.match(emptyTabs.no_orders.description, /on your website/)
  assert.equal(emptyTabs.b2b_pending.title, 'No request to answer')
  assert.deepEqual(
    filterFields.map(({ fieldname, label }) => [fieldname, label]),
    [['customer_group', 'Customer group'], ['city', 'City'], ['orders', 'Website orders']],
  )
})

test('the page says it once its own lists are made, and before it reads them', () => {
  const page = readFileSync(new URL('../../src/pages/Customers.vue', import.meta.url), 'utf8')
  const call = page.indexOf('sayWebsiteCustomers(TABS, EMPTY_TABS, FILTER_FIELDS)')
  assert.ok(call > page.indexOf('const FILTER_FIELDS') && call < page.indexOf('= useResourceList({'))
})
