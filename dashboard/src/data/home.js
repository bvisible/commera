import { language } from './boot.js'
import { count } from './format.js' //// Neoffice
import { __ } from './translation.js'

// A null `domain` leaves the domain card out: off Frappe Cloud there is no domain panel to send the owner to.
//// Neoffice — `readiness`: what the products lack to be found on Google; null until it is read, or with nothing on sale.
export function buildHomeTasks(home, domain, siteHost, readiness = null) {
  const tasks = [
    {
      key: 'products',
      noun: __('products'),
      title: __('Add your products'),
      description: __('Your store has nothing to sell until you add a product and publish it.'),
      action: __('Add product'),
      required: true,
      done: home.tasks.products,
    },
    {
      key: 'payments',
      noun: __('payments'),
      title: home.cod_enabled ? __('Take online payments') : __('Set up payments'),
      description: home.cod_enabled ? __('Cash on delivery is on. Add an online method if you want to take prepaid orders.') : __('Connect an online payment method, or offer bank transfer.') /* //// Neoffice — no COD, no Razorpay */,
      action: __('Set up payments'),
      route: '/settings/payments',
      required: !home.cod_enabled,
      done: home.tasks.payments,
    },
    {
      key: 'shipping',
      title: __('Set up shipping'),
      description: __('Add delivery options or a shipping rule so checkout can quote delivery.'),
      action: __('Set up shipping'),
      route: '/settings/shipping',
      done: home.tasks.shipping,
    },
    {
      key: 'brand',
      title: __('Make it look like your brand'),
      description: __('Add your logo, a hero image and the menu customers will browse.'),
      action: __('Customize theme'),
      route: '/storefront/theme',
      done: home.tasks.brand,
    },
  ]
  if (readiness?.total) tasks.push(buildGoogleTask(readiness)) //// Neoffice
  if (domain) tasks.push(buildDomainTask(domain, siteHost))
  return tasks
}

//// Neoffice — added: design board 35
function buildGoogleTask({ total, ready }) {
  const left = total - ready
  return {
    key: 'google',
    title: __('Be found on Google'),
    description:
      left === 1
        ? __('{0} products out of {1} are ready. The last one lacks a text, a photo or a title of its own.', [count(ready), count(total)])
        : __('{0} products out of {1} are ready. The other {2} lack a text, a photo or a title of their own.', [count(ready), count(total), count(left)]),
    action: left === 1 ? __('See the product') : __('See the {0} products', [count(left)]),
    done: !left,
  }
}
////

function buildDomainTask(domain, siteHost) {
  if (domain.status === 'ready') {
    return {
      key: 'domain',
      title: __('Make your domain primary'),
      description: __('{0} is connected. Make it the primary domain so shoppers land on it.', [domain.name]),
      action: __('Open domains'),
      route: '/settings/domains',
      done: false,
    }
  }
  if (domain.status === 'pending') {
    return {
      key: 'domain',
      title: __('Finishing your domain'),
      description: __('{0} is added. It goes live once DNS and the certificate are ready.', [domain.name]),
      action: __('View status'),
      route: '/settings/domains',
      done: false,
    }
  }
  return {
    key: 'domain',
    title: __('Add custom domain'),
    description: __('Use your own address instead of {0}.', [siteHost]),
    action: __('Add custom domain'),
    route: '/settings/domains',
    done: domain.status === 'connected',
  }
}

// Frappe Cloud / Pilot sites carry internal hostnames (such as site.local) alongside the
// public domain; they are never custom domains a merchant added and will never get TLS.
const isInternalDomain = (host) => /(^|\.)(local|localhost|internal)$/i.test(host ?? '')

export function describeDomains(domains) {
  if (!domains) return null
  const custom = domains.domains.filter((domain) => !domain.is_default && !isInternalDomain(domain.domain))
  const connected = custom.find((domain) => domain.is_primary && domain.tls)
  if (connected) return { status: 'connected', name: connected.domain }
  const ready = custom.find((domain) => domain.tls)
  if (ready) return { status: 'ready', name: ready.domain }
  if (custom.length) return { status: 'pending', name: custom[0].domain }
  return { status: 'none', name: null }
}

const LIST = new Intl.ListFormat([language, 'en'], { type: 'conjunction' })

export function listBlockers(tasks) {
  return LIST.format(tasks.map((task) => task.noun))
}

export function storeSlug(storeName) {
  return (storeName ?? '').toLowerCase().replace(/[^a-z0-9]+/g, '') || 'yourstore'
}

//// Neoffice — a published store on a website that is offline or closed is not live: visitors do not reach it.
const describeClosedSite = (siteState) => {
  if (siteState === 'offline') {
    return {
      dot: null,
      label: null,
      headline: __('Your shop is offline'),
      subline: __('Your store is published, but its address leads visitors to a sign-in page. Put the shop online to open it.'),
    }
  }
  return {
    dot: null,
    label: null,
    headline: __('Your shop is closed for maintenance'),
    subline: __('Visitors see the closed page of your shop and cannot place orders. Open it again in Settings, Shops.'),
  }
}

export function describeStoreStatus(isLive, blockerCount, siteState = 'online') { //// Neoffice — siteState
  if (isLive && siteState !== 'online') return describeClosedSite(siteState) //// Neoffice
  if (isLive) {
    return {
      dot: null,
      label: null,
      headline: __('Your store is live'),
      subline: __('Anyone with your store link can browse products and place orders.'),
    }
  }
  if (blockerCount) {
    return {
      dot: 'bg-surface-amber-7',
      label: null,
      headline: __('Your store is taking shape'),
      subline: __('Finish the essentials, then publish when you are ready.'),
    }
  }
  return {
    dot: null,
    label: null,
    headline: __('Your store is ready'),
    subline: __('Publish your store so customers can browse and place orders.'),
  }
}
