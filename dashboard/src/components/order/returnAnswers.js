//// Neoffice — added file (no upstream equivalent). The store answers the buyers' requests on the page of the order.
import { reactive } from 'vue'
import { errorMessage } from '../../data/errors.js'
import { __ } from '../../data/translation.js'
import { canRefundInstead, isBack, neverCameBack } from './returnRequest.js'

function saidOf(request, { wish, accepted }) {
  const { person } = request
  if (accepted && canRefundInstead(request)) {
    // With the goods already back, the buyer hears of it with the money.
    return isBack(request) ? __('The exchange becomes a refund.') : __('The exchange becomes a refund. {0} is told by e-mail.', [person])
  }
  if (!accepted && neverCameBack(request)) return __('Exchange closed. {0} is told by e-mail.', [person])
  if (wish === 'exchange') {
    return accepted ? __('Exchange accepted. {0} is told by e-mail.', [person]) : __('Exchange refused. {0} is told by e-mail.', [person])
  }
  return accepted ? __('Return accepted. {0} is told by e-mail.', [person]) : __('Return refused. {0} is told by e-mail.', [person])
}

/** `run` answers whether it went through and reads the order again; `receive` opens the ERP's own window; `warn` says a refusal
 *  whose request has left the page. */
export function useReturnAnswers({ action, order, isBusy, run, reload, receive, warn }) {
  // What the server refused, by request: said in its card until the next answer.
  const refusals = reactive({})
  const asked = reactive({ open: false, request: null, refuses: false })

  const ask = (request, refuses = false) => Object.assign(asked, { open: true, request, refuses })

  function forget() {
    asked.open = false
    for (const name of Object.keys(refusals)) delete refusals[name]
  }

  async function answer(request, answered = { accepted: 1 }) {
    if (isBusy()) return
    delete refusals[request.name]
    const wish = answered.wish ?? request.wish
    const isDone = await run(`return:${request.name}`, action, { name: request.name, ...answered }, saidOf(request, { ...answered, wish }))
    if (!isDone) {
      refusals[request.name] = errorMessage(action.error)
      // The stock or the request changed meanwhile: the window goes on with what is true now.
      await reload()
      const current = order()?.return_requests?.find((row) => row.name === request.name)
      if (current) {
        asked.request = current
        // Taken further by a colleague: the same button would now do something else. The card says the refusal.
        if (current.status !== request.status) asked.open = false
      } else if (!asked.open) warn(refusals[request.name])
      return
    }
    asked.open = false
    // An exchange waits for its item, and a label that failed is read here first.
    const { in_desk: isInDesk, label_error: labelError } = action.data ?? {}
    if (answered.accepted && isInDesk && wish !== 'exchange' && !labelError && !canRefundInstead(request)) receive(request)
  }

  return { refusals, asked, ask, forget, answer }
}
