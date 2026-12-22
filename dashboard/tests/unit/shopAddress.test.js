//// Neoffice — added file (no upstream equivalent).
import assert from 'node:assert/strict'
import test from 'node:test'
import { domainStateOf, servesThisPage } from '../../src/utils/shopAddress.js'

const here = { protocol: 'https:', hostname: 'shop.example' }

test('the shop that serves the page is connected, whatever the last check said', () => {
  for (const domain_state of ['unchecked', 'to_connect', 'error', 'ok']) {
    assert.equal(domainStateOf({ domain: 'shop.example', domain_state }, here), 'ok')
  }
  assert.equal(servesThisPage({ domain: 'shop.example' }, { ...here, hostname: 'www.shop.example' }), true)
})

test('another shop keeps what its check found', () => {
  assert.equal(domainStateOf({ domain: 'pro.shop.example', domain_state: 'unchecked' }, here), 'unchecked')
  assert.equal(domainStateOf({ domain: '', domain_state: 'to_connect' }, { ...here, hostname: '' }), 'to_connect')
})

test('a page read without HTTPS proves nothing', () => {
  assert.equal(domainStateOf({ domain: 'shop.example', domain_state: 'unchecked' }, { ...here, protocol: 'http:' }), 'unchecked')
})
