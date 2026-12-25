import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as Vue from 'vue'
import { compile } from '@vue/compiler-dom'
import { parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import { hasValues, reportParams } from '../../src/data/analytics.js'

//// Neoffice — `request`: what the read answered, for a report that failed (see the last test)
async function renderRevenue(months, request = {}) {
  const source = readFileSync(new URL('../../src/pages/analytics/Revenue.vue', import.meta.url), 'utf8')
  const { descriptor } = parse(source)
  const { code } = compile(descriptor.template.content, { mode: 'function', prefixIdentifiers: true })
  const render = new Function('Vue', code)(Vue)
  const state = {
    ia: { density: 44 },
    range: 'Last 12 months',
    compare: true,
    stats: [],
    months,
    rows: [],
    discounts: { given: 0, orders: 0, top: [] },
    //// Neoffice — see `request` above
    reportRequest: { loading: false, error: null, data: { months }, ...request },
    hasValues,
    reportParams,
    period: null,
    hasMonthlyActivity: true,
    money: String,
    compactMoney: String,
    errorMessage: (error) => error.message, //// Neoffice — drawn by the failed report
    noRevenueState: { icon: 'lucide-chart-line', title: 'No revenue in this period', description: 'Try a wider date range.' },
  }
  const app = Vue.createSSRApp({ render, setup: () => state })
  app.config.globalProperties.__ = (text, values = []) => text.replace(/\{(\d+)\}/g, (_match, index) => values[index])
  app.component('ListRows', {
    props: ['items'],
    render() { return Vue.h('div', this.items.map((item) => this.$slots.default({ item }))) },
  })
  app.component('EmptyState', {
    props: ['title', 'description'],
    render() { return Vue.h('p', { 'data-empty': '' }, `${this.title}|${this.description ?? ''}`) },
  })
  //// Neoffice — the figures are looked for by their own mark
  for (const name of ['ReportHeader', 'PageBody', 'List', 'ListHeader', 'ListRow', 'ListCell', 'ListSkeleton']) {
    app.component(name, { render() { return Vue.h('div', this.$slots.default?.()) } })
  }
  //// Neoffice — see above
  app.component('ReportStats', { render: () => Vue.h('div', { 'data-figures': '' }) })
  app.component('Button', { render: () => null })
  for (const name of ['ListHeaderCell', 'AreaChart', 'BarChart', 'Skeleton']) app.component(name, { render: () => null })
  return renderToString(app)
}

test('a period with revenue but no discounts does not claim there was no revenue', async () => {
  const html = await renderRevenue([{ label: 'Nov', revenue: 3199, orders: 1, aov: 3199, discounts: 0, refunds: 0 }])
  const emptyStates = [...html.matchAll(/data-empty[^>]*>([^<]*)</g)].map((match) => match[1])

  assert.ok(emptyStates.some((text) => text.startsWith('No discounts in this period')))
  assert.ok(!emptyStates.some((text) => text.startsWith('No revenue in this period')))
})

//// Neoffice — « CHF 0 » and « 0 orders » stood above « Revenue report could not be loaded »
test('a report that could not be read shows no figure', async () => {
  const failed = await renderRevenue([], { error: new Error('Out of reach'), data: null })
  assert.match(failed, /Revenue report could not be loaded/)
  assert.doesNotMatch(failed, /data-figures/)

  const kept = await renderRevenue([{ label: 'Nov', revenue: 1 }], { error: new Error('Out of reach') })
  assert.match(kept, /data-figures/)
})
