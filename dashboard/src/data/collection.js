//// Neoffice — added file (no upstream equivalent): how the buyers of a free delivery get their order, sent or collected in
//// store (commera/shipping/collected.py). Chosen on a delivery option, and before the takeover of the former shop.
import { __ } from './translation.js'

// No place: the order is sent.
export const collectionChoices = (places) => [
  { label: __('Sent to the buyer'), value: '' },
  ...places.map(({ label, value }) => ({ label: __('Collected in store: {0}', [label]), value })),
]

// What the buyers will read of the place, so that the merchant sees a wrong one.
export const addressOf = (places, place) => places.find(({ value }) => value === place)?.address ?? ''

// `choices`: {rule: place}. Nothing is taken for the merchant's answer, and no place is one.
export const isAnswered = (questions, choices) => questions.every(({ rule }) => typeof choices[rule] === 'string')
