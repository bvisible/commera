// //// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as Vue from 'vue'
import { compile } from '@vue/compiler-dom'
import { parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'

async function render(settings) {
  const source = readFileSync(new URL('../../src/components/CollectionShopPage.vue', import.meta.url), 'utf8')
  const { code } = compile(parse(source).descriptor.template.content, { mode: 'function', prefixIdentifiers: true })
  const app = Vue.createSSRApp({
    render: new Function('Vue', code)(Vue),
    setup: () => ({ settings, slideshowOptions: [], groupOptions: [], save: () => {} }),
  })
  app.config.globalProperties.__ = (text) => text
  app.component('Select', { props: ['label'], render() { return Vue.h('select', { 'aria-label': this.label }) } })
  return (await renderToString(app)).replace(/<!--[\s\S]*?-->/g, '')
}

test('a collection shows no shop page choice while the site offers none', async () => {
  assert.equal(await render({}), '')
})

test('a collection offers each choice the site has switched on, and only those', async () => {
  const both = await render({ slideshow: '', slideshows: [], listing_group: '' })
  assert.match(both, /aria-label="Slideshow"/)
  assert.match(both, /aria-label="On the categories page"/)

  const listed = await render({ listing_group: 'Category' })
  assert.doesNotMatch(listed, /aria-label="Slideshow"/)
  assert.match(listed, /aria-label="On the categories page"/)
})
