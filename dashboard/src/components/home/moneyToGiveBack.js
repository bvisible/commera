//// Neoffice — added file (no upstream equivalent): the cancelled orders whose money is to be given back, in « Needs attention »
// (orders/money_to_give_back.py). One line each: the merchant may wait for one buyer's bank details and pay another.
import { fullMoney } from '../../data/format.js'
import { __ } from '../../data/translation.js'
import { orderRoute } from '../../ia/routes.js'

const ICON = 'lucide-rotate-ccw'

export function moneyToGiveBack(told) {
  const rows = (told?.orders ?? []).map((order) => ({
    count: 1,
    icon: ICON,
    title: __('{0} to give back to {1}', [fullMoney(order.amount, order.currency), order.customer]),
    note: __('Cancelled order {0}', [order.name]),
    action: __('Open order'),
    to: orderRoute(order.name),
  }))
  if (!told?.more) return rows
  return [
    ...rows,
    {
      count: 1,
      icon: ICON,
      title: __('More cancelled orders have money to give back'),
      note: __('They show up here as you settle those above.'),
      action: __('Closed orders'),
      to: '/orders?tab=closed',
    },
  ]
}
