//// Neoffice — added file (no upstream equivalent). Escape steps a settings screen back, one layer at a time.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createEscapeHandler, isTopLayer } from '../../src/utils/escapeBack.js'

const dialog = { name: 'settings dialog' }
const menu = { name: 'menu opened over it' }
const header = { closest: () => dialog }

function press(handler, overrides = {}) {
  const event = { key: 'Escape', defaultPrevented: false, isComposing: false, ...overrides }
  event.calls = []
  event.preventDefault = () => event.calls.push('preventDefault')
  event.stopPropagation = () => event.calls.push('stopPropagation')
  handler(event)
  return event
}

function handlerFor({ element = header, layers = [dialog] } = {}) {
  const steps = []
  const handler = createEscapeHandler(
    () => element,
    () => steps.push('back'),
    () => layers,
  )
  return { handler, steps }
}

test('the last layer open is the top one, and a screen outside any layer owns none', () => {
  assert.equal(isTopLayer([dialog], dialog), true)
  assert.equal(isTopLayer([dialog, menu], dialog), false)
  assert.equal(isTopLayer([dialog, menu], menu), true)
  assert.equal(isTopLayer([], dialog), false)
  assert.equal(isTopLayer([dialog], null), false)
})

test('Escape on a screen inside the top layer goes back and keeps the dialog open', () => {
  const { handler, steps } = handlerFor()
  const event = press(handler)
  assert.deepEqual(steps, ['back'])
  assert.deepEqual(event.calls, ['preventDefault', 'stopPropagation'])
})

test('a menu or a list opened over the dialog closes first: Escape is left to it', () => {
  const { handler, steps } = handlerFor({ layers: [dialog, menu] })
  const event = press(handler)
  assert.deepEqual(steps, [])
  assert.deepEqual(event.calls, [])
})

test('another key, a key already handled and a composition are left alone', () => {
  const { handler, steps } = handlerFor()
  for (const overrides of [{ key: 'Enter' }, { defaultPrevented: true }, { isComposing: true }]) {
    assert.deepEqual(press(handler, overrides).calls, [])
  }
  assert.deepEqual(steps, [])
})

test('a part of the settings kept behind the one on screen leaves the key alone', () => {
  const { handler, steps } = handlerFor({ element: { ...header, checkVisibility: () => false } })
  assert.deepEqual(press(handler).calls, [])
  assert.deepEqual(steps, [])
  const shown = handlerFor({ element: { ...header, checkVisibility: () => true } })
  press(shown.handler)
  assert.deepEqual(shown.steps, ['back'])
})

test('a screen that is not inside a dialog is not touched', () => {
  const { handler, steps } = handlerFor({ element: { closest: () => null }, layers: [dialog] })
  assert.deepEqual(press(handler).calls, [])
  assert.deepEqual(handlerFor({ element: null }).steps, [])
  assert.deepEqual(steps, [])
})
