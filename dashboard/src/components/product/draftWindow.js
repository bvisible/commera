//// Neoffice — added file (no upstream equivalent): a small window of the product page that is left with something typed asks
//// before it is lost, as the window of a used unit does.
import { __ } from '../../data/translation'
import { confirmLeave } from '../../utils/confirmLeave'

export function useDraftWindow(form) {
  let first = ''
  const opened = () => (first = JSON.stringify(form.value))
  const beforeClose = () =>
    JSON.stringify(form.value) === first || confirmLeave(__('Discard changes?'), __('What you entered here is not saved.'), __('Discard'))
  return { opened, beforeClose }
}
