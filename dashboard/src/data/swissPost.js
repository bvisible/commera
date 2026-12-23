//// Neoffice — added file (no upstream equivalent).
//// The « La Poste » card of the delivery settings (api/admin/swiss_post.py): null while the ERP has no Swiss Post app.
import { ref } from 'vue'
import { createAdminCaller } from './adminCaller'
import { singleFlight } from '../utils/sequence'

const card = ref(null)
const isLoaded = ref(false)

const { attempt, loading } = createAdminCaller('swiss_post.')

const loadOnce = singleFlight(async () => {
  if (isLoaded.value) return
  // Who may not read it sees the other carriers and no message: the screen above already says it is read only.
  const { data, error } = await attempt('get_card', {}, { quiet: true })
  card.value = data
  isLoaded.value = !error
})

// Resolves to { data, error }: a screen shows what Swiss Post refused beside the field it is about.
async function change(method, params) {
  const answer = await attempt(method, params, { quiet: true })
  if (answer.data) card.value = answer.data
  return answer
}

export function useSwissPost() {
  return { card, loading, loadOnce, change }
}
