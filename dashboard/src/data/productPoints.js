//// Neoffice — added file (no upstream equivalent): what the page of a product still lacks (design board 24), never a score:
// what the server finds missing (commera.catalog.completeness) and the photos without words, each with where it is filled.
import { isUndescribed } from './productMedia.js'
import { __ } from './translation.js'

const ON_THE_PAGE = ['variant', 'price', 'photo', 'description', 'title']
const FOR_GOOGLE = ['barcode', 'google_category']

/** `{ points: [{ id, label, action, tab | field }], inOrder }`; `tab`: a tab of the page, `field`: a field of the card. */
export function productPoints(product) {
  const { missing = [], feed = {} } = product.google
  const isSent = feed.is_on && !feed.leaves_category_out && !feed.leaves_used_out && product.sheet?.kept_out_of_google !== true
  const judged = isSent ? [...ON_THE_PAGE, ...FOR_GOOGLE] : ON_THE_PAGE
  const lacks = judged.filter((id) => missing.includes(id))
  const photos = Object.values(product.media ?? {}).flatMap((media) => media.photos.map((photo) => isUndescribed(media, photo.image)))
  const wordless = photos.filter(Boolean).length

  const pointed = lacks.map((id) => describe(id, product))
  if (wordless) pointed.push(describeWords(wordless))
  return { points: pointed, inOrder: judged.length + (photos.length ? 1 : 0) - pointed.length }
}

function describe(id, product) {
  const hasSeveral = product.google.barcodes.length > 1
  return {
    variant: { id, label: __('Nothing to sell yet'), action: __('Add a variant'), tab: 'variants' },
    price: hasSeveral
      ? { id, label: __('A variant without a price'), action: __('Set it', null, 'A price'), tab: 'variants' }
      : { id, label: __('No price'), action: __('Set it', null, 'A price'), tab: 'price' },
    photo: { id, label: __('A photo is missing'), action: __('Add it', null, 'A photo'), tab: 'photos' },
    description: { id, label: __('No description'), action: __('Write it', null, 'A description'), tab: 'details' },
    title: { id, label: __('Same title as another product'), action: __('Change it', null, 'A title'), tab: 'details' },
    barcode: { id, label: hasSeveral ? __('A barcode is missing') : __('No barcode'), action: __('Add it', null, 'A barcode'), field: 'barcode' },
    google_category: { id, label: __('No Google category'), action: __('Choose it', null, 'A category'), field: 'category' },
  }[id]
}

const describeWords = (count) => ({
  id: 'words',
  label: count > 1 ? __('{0} photos without a description', [count]) : __('A photo without a description'),
  action: count > 1 ? __('Describe them', null, 'Photos') : __('Describe it', null, 'A photo'),
  tab: 'photos',
})

export function pointsSentence({ points, inOrder }) {
  if (!points.length) return __('Nothing to complete, everything is in order.')
  return points.length > 1 ? __('{0} points to complete, {1} in order', [points.length, inOrder]) : __('1 point to complete, {0} in order', [inOrder])
}
