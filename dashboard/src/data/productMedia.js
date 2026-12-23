//// Neoffice — added file (no upstream equivalent): the nine points a photo can keep when it is cropped, the values of
// `custom_cover_focus` (commera.webshop_catalog.listing), and the words a photo is missing.
import { __ } from './translation.js'

const NEAR = '12%'
const MIDDLE = '50%'
const FAR = '88%'

export const focusPoints = () => [
  { value: 'Top Left', x: NEAR, y: NEAR, crop: 'left top', label: __('Top left') },
  { value: 'Top', x: MIDDLE, y: NEAR, crop: 'center top', label: __('Top', null, 'Point of a photo') },
  { value: 'Top Right', x: FAR, y: NEAR, crop: 'right top', label: __('Top right') },
  { value: 'Left', x: NEAR, y: MIDDLE, crop: 'left center', label: __('Left', null, 'Point of a photo') },
  { value: 'Center', x: MIDDLE, y: MIDDLE, crop: 'center center', label: __('Centre', null, 'Point of a photo') },
  { value: 'Right', x: FAR, y: MIDDLE, crop: 'right center', label: __('Right', null, 'Point of a photo') },
  { value: 'Bottom Left', x: NEAR, y: FAR, crop: 'left bottom', label: __('Bottom left') },
  { value: 'Bottom', x: MIDDLE, y: FAR, crop: 'center bottom', label: __('Bottom', null, 'Point of a photo') },
  { value: 'Bottom Right', x: FAR, y: FAR, crop: 'right bottom', label: __('Bottom right') },
]

export const focusPosition = (value) => focusPoints().find((point) => point.value === value)?.crop ?? 'center center'

// The words a photo is missing: a buyer who does not see it, and Google, know nothing of it.
export const isUndescribed = (media, image) => {
  const photo = media?.photos.find((each) => each.image === image)
  return Boolean(photo) && !photo.description.trim()
}
