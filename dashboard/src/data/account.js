import { openSettings } from '../ia/settings'
import { useMethodAction } from './api'
import { openAppearancePicker } from '../ia/appearancePicker'
import { openLanguagePicker } from '../ia/languagePicker'
import { canBuildCustomPlugins, isAdmin } from './boot'
import { openStorefront } from './storefront'
import { __ } from './translation'

// What the desktop store menu and the phone's Menu page both offer: the things that
// are about the account, not about the page you are on.
export function useAccountMenu() {
  const logoutAction = useMethodAction('logout', { quiet: true })

  // `location.replace`, not router push: the server cleared the session cookie,
  // so keeping the in-memory shell would 403 behind a logged-in screen.
  async function logout() {
    // Redirect either way: a failed logout may still have cleared the session,
    // and landing on /login lets the merchant retry instead of being stranded.
    await logoutAction.submit().catch(() => {})
    window.location.replace('/login')
  }

  return [
    //// Neoffice — no « Profile »: a person's account and password are Neoffice's (NOT_OFFERED, ia/neoSettingsTabs.js).
    //// Neoffice — « Réglages » (msgctxt): the bare word takes the desk's « Paramètres », the settings of the whole ERP.
    (isAdmin || canBuildCustomPlugins) && { label: __('Settings', null, 'Commera'), icon: 'lucide-settings', onClick: () => openSettings() },
    { label: __('Appearance'), icon: 'lucide-sun-moon', onClick: openAppearancePicker },
    { label: __('Language'), icon: 'lucide-languages', onClick: openLanguagePicker },
    isAdmin && { label: __('View storefront'), icon: 'lucide-external-link', onClick: openStorefront },
    { label: __('Log out'), icon: 'lucide-log-out', onClick: logout },
  ].filter(Boolean)
}
