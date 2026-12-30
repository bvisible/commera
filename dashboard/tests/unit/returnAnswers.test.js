//// Neoffice — added file (no upstream equivalent). The store answers a request: a refusal of the server stays under the eyes.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { useReturnAnswers } from '../../src/components/order/returnAnswers.js'

const request = { name: 'RET-2026-00007', person: 'Camille Vuille', wish: 'exchange' }

function answers({ error = null, data = {}, after = [request], isBusy = false } = {}) {
  const calls = []
  const order = { return_requests: [request] }
  const action = { error, data }
  const store = useReturnAnswers({
    action,
    order: () => order,
    isBusy: () => isBusy,
    warn: (text) => calls.push({ warn: text }),
    run: async (key, _action, params, message) => {
      calls.push({ key, params, message })
      if (!error) order.return_requests = after
      return !error
    },
    reload: async () => {
      calls.push('reload')
      order.return_requests = after
    },
    receive: (received) => calls.push({ receive: received.name }),
  })
  return { ...store, calls }
}

test('a request is accepted as the buyer asked it, and the store stays on the order of an exchange', async () => {
  const store = answers({ data: { in_desk: true } })
  await store.answer(request)

  assert.deepEqual(store.calls, [
    { key: 'return:RET-2026-00007', params: { name: 'RET-2026-00007', accepted: 1 }, message: 'Exchange accepted. Camille Vuille is told by e-mail.' },
  ])
})

test('an accepted refund goes on in the window of the ERP, unless its label is missing', async () => {
  const store = answers({ data: { in_desk: true } })
  await store.answer({ ...request, wish: 'refund' })
  assert.deepEqual(store.calls.at(-1), { receive: 'RET-2026-00007' })
  assert.equal(store.calls[0].message, 'Return accepted. Camille Vuille is told by e-mail.')

  const unlabelled = answers({ data: { in_desk: true, label_error: 'Swiss Post refuses this label.' } })
  await unlabelled.answer({ ...request, wish: 'refund' })
  assert.equal(unlabelled.calls.length, 1)
})

test('the window sends what was chosen in it, then closes', async () => {
  const store = answers()
  store.ask(request)
  assert.deepEqual({ ...store.asked }, { open: true, request, refuses: false })
  await store.answer(request, { accepted: 1, wish: 'refund', paid_by: 'shop', label_kind: 'own', word: 'Sorry.' })

  assert.deepEqual(store.calls[0].params, { name: 'RET-2026-00007', accepted: 1, wish: 'refund', paid_by: 'shop', label_kind: 'own', word: 'Sorry.' })
  assert.equal(store.calls[0].message, 'Return accepted. Camille Vuille is told by e-mail.')
  assert.equal(store.asked.open, false)
})

test('a refusal of the store says so, for a return and for an exchange', async () => {
  const store = answers({ after: [] })
  store.ask(request, true)
  await store.answer(request, { accepted: 0, word: 'The item was used.' })
  await store.answer({ ...request, wish: 'refund' }, { accepted: 0, word: '' })

  assert.deepEqual(store.calls.map((call) => call.message), [
    'Exchange refused. Camille Vuille is told by e-mail.',
    'Return refused. Camille Vuille is told by e-mail.',
  ])
})

test('an exchange given up for the money says so, and does not open the window of goods that are not there', async () => {
  const given = { accepted: 1, wish: 'refund', word: '' }
  const kept = { order: 'CMD-2026-0461', is_settled: false, shipped_on: null }
  const waiting = answers({ data: { in_desk: true } })
  await waiting.answer({ ...request, status: 'accepted', exchange: kept }, given)
  assert.deepEqual(waiting.calls, [
    { key: 'return:RET-2026-00007', params: { name: 'RET-2026-00007', ...given }, message: 'The exchange becomes a refund. Camille Vuille is told by e-mail.' },
  ])

  // The goods are back: the buyer hears of it with the money.
  const back = answers({ data: { in_desk: true } })
  await back.answer({ ...request, status: 'received', exchange: kept }, given)
  assert.deepEqual(back.calls.map((call) => call.message), ['The exchange becomes a refund.'])
})

test('an exchange whose first item never came back is closed, not refused', async () => {
  const store = answers({ after: [] })
  await store.answer({ ...request, status: 'accepted', exchange: { order: 'CMD-2026-0461', shipped_on: '2026-03-21' } }, { accepted: 0, word: '' })
  assert.equal(store.calls[0].message, 'Exchange closed. Camille Vuille is told by e-mail.')
})

test('a request a colleague took further meanwhile closes the window: its button would do something else', async () => {
  const taken = { ...request, status: 'accepted' }
  const store = answers({ error: new Error('ValidationError: This request is already answered.'), after: [taken] })
  store.ask({ ...request, status: 'requested' })
  await store.answer({ ...request, status: 'requested' }, { accepted: 1, wish: 'exchange' })
  assert.deepEqual([store.asked.open, store.refusals[request.name]], [false, 'This request is already answered.'])
})

test('what the server refuses is kept beside the request, its window stays open and the stock is read again', async () => {
  const soldOut = { ...request, can_exchange: false }
  const store = answers({ error: new Error('ValidationError: The mug is sold out.'), after: [soldOut] })
  store.ask(request)
  await store.answer(request, { accepted: 1, wish: 'exchange' })

  assert.equal(store.refusals[request.name], 'The mug is sold out.')
  assert.equal(store.asked.open, true)
  assert.equal(store.asked.request.can_exchange, false)
  assert.equal(store.calls.at(-1), 'reload')
})

test('a request a colleague answered meanwhile leaves the page: its refusal is said all the same', async () => {
  const store = answers({ error: new Error('ValidationError: This request is already answered.'), after: [] })
  await store.answer(request)
  assert.deepEqual(store.calls.at(-1), { warn: 'This request is already answered.' })
})

test('nothing is answered while the page is busy with something else', async () => {
  const store = answers({ isBusy: true })
  await store.answer(request)
  assert.deepEqual([store.calls, { ...store.refusals }], [[], {}])
})

test('another try takes the last refusal away, and another order starts with none', async () => {
  const store = answers()
  store.refusals[request.name] = 'The mug is sold out.'
  await store.answer(request)
  assert.equal(store.refusals[request.name], undefined)

  store.refusals[request.name] = 'The mug is sold out.'
  store.ask(request)
  store.forget()
  assert.deepEqual([{ ...store.refusals }, store.asked.open], [{}, false])
})
