// //// Neoffice — added file (no upstream equivalent): the way back to Neoffice on a phone. The chrome's dock and its menu
// //// are a computer's; the phone draws neither, so the "More" sheet opens with this row.
import { bootValue, isAdmin } from '../data/boot'

// Nobody but the store's admin: any other account of this dashboard is sent back here from the desk (commera/roles.py,
// redirect_commera_users_from_desk), so the row would turn in circles. The drawing and the desk's home are the theme's.
export const officeRow =
  isAdmin && bootValue('neoffice_theme', false)
    ? { label: 'Neoffice', href: '/app', icon: '/assets/neoffice_theme/icons/streamline/house.svg' }
    : null
