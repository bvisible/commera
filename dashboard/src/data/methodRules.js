//// Neoffice — added file (no upstream equivalent).
// The rules of a payment method (the shops and customer groups it is offered to, its surcharge, terms and minimum age), read
// and written one method at a time. One caller per method: a shared one would abort the reads that run side by side.
import { reactive } from 'vue'
import { createAdminCaller } from './adminCaller'

export const methodRules = reactive({})
const callers = {}
const queues = {}

function callerFor(slug) {
  callers[slug] ??= createAdminCaller('payments.')
  return callers[slug]
}

export async function loadRules(slug) {
  const data = await callerFor(slug).call('get_payment_method_rules', { slug })
  if (data) methodRules[slug] = data
  return data
}

// Writes of one method wait their turn, so a later answer never overwrites a newer choice.
export function saveRules(slug, changes) {
  const write = async () => {
    const data = await callerFor(slug).call('save_payment_method_rules', { slug, rules: changes })
    if (data) methodRules[slug] = data
    return data
  }
  queues[slug] = (queues[slug] ?? Promise.resolve()).then(write, write)
  return queues[slug]
}
