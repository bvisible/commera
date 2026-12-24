//// Neoffice — added file (no upstream equivalent).
// Upstream's shop is the whole business. Ours shares its ERP with the desk and the till, so the customers list is the
// website's and says so. Its tab of requests holds those of visitors too, in a shop that sells to no business yet.
import { __ } from '../../data/translation.js'

export function sayWebsiteCustomers(tabs, emptyTabs, filterFields) {
  tabs.find(({ value }) => value === 'b2b_pending').label = __('Business account requests')
  emptyTabs.no_orders.description = __('Customers who have not ordered on your website yet show up here.')
  emptyTabs.b2b_pending = {
    title: __('No request to answer'),
    description: __('What your visitors and your customers ask for shows here.'),
  }
  filterFields.find(({ fieldname }) => fieldname === 'orders').label = __('Website orders')
  // The Wholesale page opens a customer group's customers here.
  filterFields.unshift({ fieldname: 'customer_group', label: __('Customer group'), fieldtype: 'Data' })
}
