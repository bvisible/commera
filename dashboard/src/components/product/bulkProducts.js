//// Neoffice — added file (no upstream equivalent).
import { __ } from '../../data/translation.js'

/** The words of the actions on the ticked products: the menu's groups, what a product lacks, what a report says. */

const POINTS = {
  variant: __('No variant'),
  price: __('No price'),
  photo: __('No photo'),
  description: __('No description'),
  title: __('Same title as another product'),
  barcode: __('No barcode'),
  google_category: __('No Google category'),
}

export const pointsText = (points) => (points ?? []).map((point) => POINTS[point] ?? point).join(' · ')

export const productsText = (count) => (count === 1 ? __('1 product') : __('{0} products', [count]))

export const tickedText = (count) => (count === 1 ? __('1 product ticked') : __('{0} products ticked', [count]))

/** The groups of « All the actions » (design board 25). `noneOnline`: nothing ticked is online, so nothing to take off. */
export function bulkMenu({ open, changeCollection, noneOnline }) {
  return [
    {
      group: __('Online'),
      options: [
        { label: __('Publish'), icon: 'lucide-globe', onClick: () => open('publish') },
        { label: __('Unpublish'), icon: 'lucide-eye-off', disabled: noneOnline, onClick: () => open('unpublish') },
      ],
    },
    {
      group: __('Filing'),
      options: [
        { label: __('Add to a collection'), icon: 'lucide-folder-plus', onClick: () => changeCollection('add') },
        { label: __('Remove from a collection'), icon: 'lucide-folder-minus', onClick: () => changeCollection('remove') },
        { label: __('Change the category'), icon: 'lucide-folder-tree', onClick: () => open('category') },
        { label: __('Change the brand'), icon: 'lucide-badge', onClick: () => open('brand') },
      ],
    },
    {
      group: __('Price'),
      options: [{ label: __('Change the price'), icon: 'lucide-tag', onClick: () => open('price') }],
    },
    {
      group: __('Google'),
      options: [
        { label: __('Choose the Google category'), icon: 'lucide-shapes', onClick: () => open('google_category') },
        { label: __('Google Shopping'), icon: 'lucide-shopping-bag', onClick: () => open('google_shopping') },
      ],
    },
    {
      group: __('Labels'),
      options: [{ label: __('Print the labels'), icon: 'lucide-printer', onClick: () => open('labels') }],
    },
  ]
}

const DONE = {
  publish: (count) => (count === 1 ? __('1 product published') : __('{0} products published', [count])),
  unpublish: (count) => (count === 1 ? __('1 product taken offline') : __('{0} products taken offline', [count])),
  price: (count) => (count === 1 ? __('1 price changed') : __('The prices of {0} products changed', [count])),
}
const changed = (count) => (count === 1 ? __('1 product changed') : __('{0} products changed', [count]))

export function reportTitle({ action, status, changed: count }) {
  if (status === 'stopped') return __('The work stopped on the way')
  if (status !== 'done') return __('Work in progress')
  return (DONE[action] ?? changed)(count)
}

/** Whether a finished report has something to read beyond its title. */
export const hasMoreToSay = ({ status, aside, notes }) => status !== 'done' || Boolean(aside?.length || notes?.length)
