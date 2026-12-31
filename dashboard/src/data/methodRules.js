//// Neoffice — added file (no upstream equivalent).
// The rules of a payment method (the shops and customer groups it is offered to, its surcharge, terms and minimum age), read
// and written one method at a time. One caller per method: a shared one would abort the reads that run side by side.
import { reactive, ref } from 'vue'
import { createAdminCaller } from './adminCaller'

export const methodRules = reactive({})
const callers = {}
const queues = {}

function callerFor(slug) {
  callers[slug] ??= createAdminCaller('payments.')
  return callers[slug]
}

// The rules of every method, in one read: the list shows them all. A method written meanwhile keeps its newer answer.
let reading = null
export function loadAllRules() {
  const written = new Set()
  reading ??= { written, done: readAll(written).finally(() => (reading = null)) }
  return reading.done
}
async function readAll(written) {
  const data = await callerFor('').call('get_payment_methods_rules')
  for (const [slug, rules] of Object.entries(data ?? {})) if (!written.has(slug)) methodRules[slug] = rules
}

// The order just chosen, first to last: the list shows it at once, and goes back to the one before when it is refused.
export const chosenOrder = ref([])
const orderCaller = createAdminCaller('neo_payment_order.')
export async function saveOrder(slugs) {
  const before = chosenOrder.value
  chosenOrder.value = slugs
  const data = await orderCaller.call('save_payment_order', { slugs })
  if (!data && chosenOrder.value === slugs) chosenOrder.value = before
  return data
}

// Writes of one method wait their turn, so a later answer never overwrites a newer choice.
export function saveRules(slug, changes) {
  const write = async () => {
    reading?.written.add(slug)
    const data = await callerFor(slug).call('save_payment_method_rules', { slug, rules: changes })
    if (data) methodRules[slug] = data
    return data
  }
  queues[slug] = (queues[slug] ?? Promise.resolve()).then(write, write)
  return queues[slug]
}
