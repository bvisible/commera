//// Neoffice — added file (no upstream equivalent): under a contact field left empty, what the shop shows in its place and
//// where it comes from (commera/shop_contact.py), so that the merchant knows it and can change it.
import { __ } from './translation.js'

export function contactHint(field, value, shown) {
  if (!shown || String(value ?? '').trim()) return ''
  const inPlace = field === 'contact_email' ? shown.email : shown.phone
  if (inPlace) return __('Your shop shows {0}, from the company {1}.', [inPlace, shown.company])
  if (field === 'contact_email') return __('Your shop shows no email address. An online shop has to give one.')
  if (shown.email) return __('Your shop shows no phone number.')
  return shown.page ? __('Your shop sends its visitors to its contact page.') : ''
}
