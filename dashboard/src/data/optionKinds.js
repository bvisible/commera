// //// Neoffice — added file (no upstream equivalent): the attributes designated as colours and sizes, said on the
// //// Item Attribute (option_kinds.py). Their names decide nothing.
import { reactive } from 'vue'
import { bootValue } from './boot.js'

export const optionKinds = reactive(bootValue('option_kinds', { colour: ['Color'], size: ['Size'] }))

export function setOptionKind(attribute, kind) {
  for (const list of [optionKinds.colour, optionKinds.size]) {
    const index = list.indexOf(attribute)
    if (index !== -1) list.splice(index, 1)
  }
  if (kind === 'Colour') optionKinds.colour.push(attribute)
  if (kind === 'Size') optionKinds.size.push(attribute)
}
