// //// Neoffice — added file (no upstream equivalent): the way back to Neoffice on a phone. The chrome's dock and its menu
// //// are a computer's; the phone draws neither, so its Menu page opens with this row.
import { bootValue } from '../data/boot'

// Not for an account the desk sends back here (commera/platform/roles.py, is_commera_user_only): the row would turn in circles, as the
// house of the computer's dock would, which the theme takes away by the same rule. The drawing and the desk's home are the theme's.
export const officeRow =
  bootValue('has_desk', false) && bootValue('neoffice_theme', false)
    ? { label: 'Neoffice', href: '/app', icon: '/assets/neoffice_theme/icons/streamline/house.svg' }
    : null
