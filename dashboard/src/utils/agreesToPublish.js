//// Neoffice — added file (no upstream equivalent)
import { __ } from '../data/translation'
import { askConfirm } from './confirmDialog'

/**
 * Quest's question before somebody else's automation is published (quest_flows.take_over_question): it then runs with
 * the rights of whoever publishes it. True at once when there is nothing to ask.
 */
export function agreesToPublish(title, question) {
  if (!question) return Promise.resolve(true)
  return askConfirm({ title, message: question, confirmLabel: __('Publish'), cancelLabel: __('Cancel'), confirmTheme: 'gray' })
}
