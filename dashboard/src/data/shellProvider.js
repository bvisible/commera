//// Neoffice — added file (no upstream equivalent): the shop's group « In Commera » of the desk's own answering bar, which nora's
//// door (nora_shell_bar.js) brings to this page. It holds no server call and no component: the page hands it the reads, the
//// commands and the router. The bar draws it first (the shop's rows), then its own groups (« In Neoffice »).
import { exactMoney, priceRange, statusTheme } from './format.js'
import { __ } from './translation.js'
import { foundOrderRoute } from '../components/order/parcelPapers.js'
import { customerRoute, orderRoute, productRoute } from '../ia/routes.js'

const RECORDS_PER_KIND = 3
const COMMANDS_SHOWN = 3

// The pill's colour is the order screens' own: the theme of its state, in the bar's four tones.
const TONES = { green: 'ok', amber: 'warn', orange: 'warn', red: 'danger', blue: 'info' }

export const toneOf = (stateKey) => TONES[statusTheme(stateKey)] ?? 'plain'

// The bar's cards wear the icon of a document's kind: each row says which kind it is (the product is an Item, the order a
// Sales Order); a collection and a command are no document.
const DOCTYPES = { product: 'Item', order: 'Sales Order', customer: 'Customer', command: 'Page' }

// The documents the shop shows in its own screens: the bar opens one of these here, never in the desk (the shop's person
// asked from the shop). A kind the shop has no screen for goes to the desk, as it does everywhere else.
const OPENERS = { Item: productRoute, 'Sales Order': orderRoute, Customer: customerRoute }

// One of each kind in turn (a product, an order, a customer, a collection, a gesture, then the second of each...): the first
// rows the bar shows cover everything the words found, not five products and nothing else.
export function interleave(lists) {
  const rows = []
  for (let at = 0; lists.some((list) => at < list.length); at += 1) {
    lists.forEach((list) => at < list.length && rows.push(list[at]))
  }
  return rows
}

const commandIcon = (command) => {
  if (command.id.startsWith('go:')) return 'go'
  if (command.id.startsWith('settings')) return 'cog'
  return 'plus'
}

export function productRow(product, push) {
  return {
    id: `product:${product.name}`,
    kind: 'record',
    icon: 'box',
    doctype: DOCTYPES.product,
    title: product.title,
    sub: priceRange(product.price_from, product.price_to),
    run: () => push(productRoute(product.name)),
  }
}

export function orderRow(order, push, searched = '') {
  const customer = order.customer ?? ''
  const total = order.total == null ? '' : exactMoney(order.total)
  return {
    id: `order:${order.name}`,
    kind: 'record',
    icon: 'order',
    doctype: DOCTYPES.order,
    title: order.name,
    sub: [customer, total].filter(Boolean).join(' · '),
    pill: order.state?.label ? { text: order.state.label, tone: toneOf(order.state.key) } : undefined,
    run: () => push(foundOrderRoute(order.name, searched)),
  }
}

export function customerRow(customer, push) {
  return {
    id: `customer:${customer.id}`,
    kind: 'record',
    icon: 'user',
    doctype: DOCTYPES.customer,
    title: customer.name,
    sub: customer.city ?? '',
    run: () => push(customerRoute(customer.id)),
  }
}

export function collectionRow(collection, push) {
  return {
    id: `collection:${collection.name}`,
    kind: 'record',
    icon: 'tag',
    title: collection.title,
    sub: collection.count === 1 ? __('1 product') : __('{0} products', [collection.count]),
    run: () => push({ name: 'CollectionDetail', params: { id: collection.name } }),
  }
}

export function commandRow(command) {
  return {
    id: `command:${command.id}`,
    kind: 'command',
    icon: commandIcon(command),
    doctype: DOCTYPES.command,
    title: command.label,
    sub: command.suffix ?? '',
    run: command.run,
  }
}

// `reads`: four `(params) => Promise<answer | null>` (a refusal is `null`); `starters`: empty where Nora is not offered
// (the bar's home writes them as its examples, her conversation offers them on an empty thread).
export function commeraProvider({ push, reads, commands, starters }) {
  return {
    id: 'commera',
    get label() {
      return __('In Commera')
    },
    here: () => true,
    // `true` when the shop opened it: nora's door (nora_shell_bar.js) then leaves the desk's address alone.
    open(doctype, name) {
      const routeOf = OPENERS[doctype]
      if (!routeOf || !name) return false
      push(routeOf(name))
      return true
    },
    rest: () => ({
      starters: starters.map((starter) => ({ id: starter.id, label: starter.label, prompt: starter.prompt })),
    }),
    async search(text) {
      const search = String(text ?? '').trim()
      if (!search) return []
      const params = { search, page_length: RECORDS_PER_KIND }
      const [products, orders, customers, collections] = await Promise.all([
        reads.products(params),
        reads.orders(params),
        reads.customers(params),
        reads.collections(params),
      ])
      return interleave([
        (products?.products ?? []).map((product) => productRow(product, push)),
        (orders?.orders ?? []).map((order) => orderRow(order, push, search)),
        (customers?.customers ?? []).map((customer) => customerRow(customer, push)),
        (collections?.collections ?? []).slice(0, 2).map((collection) => collectionRow(collection, push)),
        commands(search).slice(0, COMMANDS_SHOWN).map(commandRow),
      ])
    },
  }
}
