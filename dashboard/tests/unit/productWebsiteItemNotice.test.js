// //// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as Vue from 'vue'
import { compile } from '@vue/compiler-dom'
import { parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'

async function render(websiteItem) {
  const source = readFileSync(new URL('../../src/components/product/ProductWebsiteItemNotice.vue', import.meta.url), 'utf8')
  const { descriptor } = parse(source)
  const { code } = compile(descriptor.template.content, { mode: 'function', prefixIdentifiers: true })
  const renderFn = new Function('Vue', code)(Vue)
  const app = Vue.createSSRApp({ render: renderFn, setup: () => ({ websiteItem, openAction: { label: 'Open the Website Item' } }) })
  app.config.globalProperties.__ = (text) => text
  app.component('Alert', {
    props: ['title', 'description', 'primaryAction'],
    render() {
      return Vue.h('div', { class: 'alert' }, [this.title, this.description, this.primaryAction?.label])
    },
  })
  return (await renderToString(app)).replace(/<!--[\s\S]*?-->/g, '')
}

test('a product that follows a Website Item says so and offers to open it', async () => {
  const html = await render('WEB-ITM-0001')

  assert.match(html, /This product follows its Website Item/)
  assert.match(html, /replaced when that one changes/)
  assert.match(html, /Open the Website Item/)
})

test('a product with no Website Item says nothing', async () => {
  const html = await render(null)

  assert.doesNotMatch(html, /Website Item/)
})
