//// Neoffice — added file (no upstream equivalent).
// The actions on the ticked products (commera.api.admin.bulk_products): the job runs on the server, this follows its report.
import { onScopeDispose, ref } from 'vue'
import { createAdminCaller } from './adminCaller'

const { attempt } = createAdminCaller('bulk_products.')
const POLL_MS = 1000
const LOST_POLLS = 10

// The error comes back for the window that asked: it is said there, not in a toast.
export const callBulk = (method, params) => attempt(method, params, { quiet: true })

export function useBulkJob(onEnd) {
  const report = ref(null)
  const isRunning = ref(false)
  let timer = null
  onScopeDispose(() => clearTimeout(timer))

  // Resolves to the refusal, or null once the job is queued.
  async function start(action, items, values = {}) {
    if (isRunning.value) return null
    isRunning.value = true
    const { data, error } = await callBulk('start', { action, item_codes: items, values })
    if (error) {
      isRunning.value = false
      return error
    }
    report.value = data
    timer = setTimeout(follow, POLL_MS)
    return null
  }

  // Goes on with a job that was stopped; still at work after all, it is followed again. Resolves to the refusal, or null.
  async function resume() {
    if (isRunning.value) return null
    isRunning.value = true
    const { data, error } = await callBulk('resume', { job: report.value.job })
    if (error) {
      isRunning.value = false
      return error
    }
    report.value = data
    timer = setTimeout(follow, POLL_MS)
    return null
  }

  async function follow(lost = 0) {
    const { data, error } = await callBulk('get_status', { job: report.value.job })
    // A cut line does not stop the job: ask again before saying it is lost.
    if (error && lost < LOST_POLLS) {
      timer = setTimeout(() => follow(lost + 1), POLL_MS * 2)
      return
    }
    report.value = data ?? { ...report.value, status: 'stopped' }
    if (['queued', 'running'].includes(report.value.status)) {
      timer = setTimeout(follow, POLL_MS)
      return
    }
    isRunning.value = false
    onEnd?.(report.value)
  }

  return { report, isRunning, start, resume }
}
