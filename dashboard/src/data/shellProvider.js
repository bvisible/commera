//// Neoffice — added file (no upstream equivalent): the shop's group « In Commera » of the shell's search bar (nora_shell_bar.js).
//// It holds no server call and no component: the page hands it the reads, the commands and the router.
import { exactMoney, priceRange, statusTheme } from './format.js'
import { __ } from './translation.js'
import { customerRoute, orderRoute, productRoute } from '../ia/routes.js'

const RECORDS_PER_KIND = 5
const COMMANDS_SHOWN = 6

// The pill's colour is the order screens' own: the theme of its state, in the bar's four tones.
const TONES = { green: 'ok', amber: 'warn', orange: 'warn', red: 'danger', blue: 'info' }

export const toneOf = (stateKey) => TONES[statusTheme(stateKey)] ?? 'plain'

// The places offered before anything is typed; a place the shop does not have is left out.
export const REST_PLACES = ['/orders', '/products', '/customers', '/discounts']

// What a ticked row is called in the bar's chip (« Orders · 3 ticked »).
const SELECTION_LABELS = () => ({ 'Sales Order': __('Orders'), Item: __('Products'), Customer: __('Customers') })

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
    title: product.title,
    sub: priceRange(product.price_from, product.price_to),
    run: () => push(productRoute(product.name)),
  }
}

export function orderRow(order, push) {
  const customer = order.customer ?? ''
  const total = order.total == null ? '' : exactMoney(order.total)
  return {
    id: `order:${order.name}`,
    kind: 'record',
    icon: 'order',
    title: order.name,
    sub: [customer, total].filter(Boolean).join(' · '),
    pill: order.state?.label ? { text: order.state.label, tone: toneOf(order.state.key) } : undefined,
    run: () => push(orderRoute(order.name)),
  }
}

export function customerRow(customer, push) {
  return {
    id: `customer:${customer.id}`,
    kind: 'record',
    icon: 'user',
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
    sub: __('{0} products', [collection.count]),
    run: () => push({ name: 'CollectionDetail', params: { id: collection.name } }),
  }
}

export function commandRow(command) {
  return {
    id: `command:${command.id}`,
    kind: 'command',
    icon: commandIcon(command),
    title: command.label,
    sub: command.suffix ?? '',
    run: command.run,
  }
}

// `reads`: four `(params) => Promise<answer | null>` (a refusal is `null`); `starters`: empty where Nora is not offered.
export function commeraProvider({ push, reads, commands, places, starters, where }) {
  return {
    id: 'commera',
    get label() {
      return __('In Commera')
    },
    here: () => true,
    get placeholder() {
      return __('Search products, orders and customers, or type a command…')
    },
    context: () => where(),
    selectionLabel: (doctype) => SELECTION_LABELS()[doctype] ?? doctype,
    rest: () => ({
      goTo: REST_PLACES.map((to) => places().find((place) => place.to === to))
        .filter(Boolean)
        .map((place) => ({ id: place.to, label: place.label, run: place.run })),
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
      return [
        ...(products?.products ?? []).map((product) => productRow(product, push)),
        ...(orders?.orders ?? []).map((order) => orderRow(order, push)),
        ...(customers?.customers ?? []).map((customer) => customerRow(customer, push)),
        ...(collections?.collections ?? []).map((collection) => collectionRow(collection, push)),
        ...commands(search).slice(0, COMMANDS_SHOWN).map(commandRow),
      ]
    },
  }
}
