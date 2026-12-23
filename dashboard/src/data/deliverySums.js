//// Neoffice — added file (no upstream equivalent): the two sums of a delivery price that depends on the order. The buyer reads
//// one with its tax, the ERP's rule keeps one before tax: a merchant who sees only one of them types the wrong one.
import { exactMoney as money } from './format.js'
import { __ } from './translation.js'

export function beforeTaxLabel(net, pricesIncludeTax) {
  return pricesIncludeTax && Number(net) ? __('{0} before tax', [money(net)]) : ''
}

export function freeFromLabel({ shown, net }) {
  return shown === net
    ? __('Free from {0}', [money(shown)])
    : __('Free from {0} tax included ({1} before tax in the rule)', [money(shown), money(net)])
}

// Number() reads « 99,90 » and « 1'000 » as nothing, and the form saved that as 0: a delivery free for everybody.
// NaN for what is no amount, « 1,000 » and « 1.000 » among them: a thousand for some, one for others.
export function typedAmount(text) {
  const plain = String(text ?? '').replace(/[\s'’]/g, '')
  if (!plain) return 0
  return /^\d+(?:[.,]\d{1,2})?$/.test(plain) ? Number(plain.replace(',', '.')) : NaN
}
