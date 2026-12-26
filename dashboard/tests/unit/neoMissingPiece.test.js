// //// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { pieceOfScreen } from '../../src/utils/neoMissingPiece.js'

const gone = () => Promise.reject(new TypeError('Failed to fetch dynamically imported module: /assets/MobileLayout-old.js'))
const settled = (promise) => Promise.race([promise.then((value) => value, (error) => error), new Promise((done) => setTimeout(done, 20, 'waits'))])

function makeView({ typed = false, windowOpen = false } = {}) {
  const view = new EventTarget()
  const store = new Map()
  const seen = { reloads: 0, told: 0 }
  Object.assign(view, {
    Event,
    sessionStorage: { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) },
    location: { reload: () => (seen.reloads += 1) },
    document: { querySelectorAll: () => (windowOpen ? [{ getClientRects: () => [{}] }] : []) },
  })
  if (typed) view.addEventListener('beforeunload', (event) => event.preventDefault())
  return { view, seen, tell: async () => (seen.told += 1) }
}

test('a piece that is there is given as it is', async () => {
  const { view, seen, tell } = makeView()
  assert.equal(await pieceOfScreen(async () => 'phone', { view, tell })(), 'phone')
  assert.deepEqual(seen, { reloads: 0, told: 0 })
})

test('a piece an update took away reloads the page, and only once', async () => {
  const { view, seen, tell } = makeView()
  assert.equal(await settled(pieceOfScreen(gone, { view, tell, fallback: 'desk' })()), 'waits')
  assert.deepEqual(seen, { reloads: 1, told: 0 })
  assert.equal(await settled(pieceOfScreen(gone, { view, tell, fallback: 'desk' })()), 'desk')
  assert.deepEqual(seen, { reloads: 1, told: 1 })
})

for (const [what, state] of [['a page with unsaved work', { typed: true }], ['an open window', { windowOpen: true }]])
  test(`${what} is never reloaded: it says so and keeps the shell it has`, async () => {
    const { view, seen, tell } = makeView(state)
    assert.equal(await settled(pieceOfScreen(gone, { view, tell, fallback: 'desk' })()), 'desk')
    assert.deepEqual(seen, { reloads: 0, told: 1 })
  })

test('another failure is not hidden', async () => {
  const { view, seen, tell } = makeView()
  const failure = await settled(pieceOfScreen(() => Promise.reject(new Error('a bug in the piece')), { view, tell, fallback: 'desk' })())
  assert.equal(failure.message, 'a bug in the piece')
  assert.deepEqual(seen, { reloads: 0, told: 0 })
})
