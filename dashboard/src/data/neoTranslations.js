//// Neoffice — added file (no upstream equivalent)
import { openSettings } from '../ia/settingsRoute'
import { useTranslationOverview } from './translations'

const { overview } = useTranslationOverview()

// The theme's languages are set on its Translation Settings form: one added in Commera would serve no page, and the Settings
// space (/app/setup) is the administrator's, so it sends a merchant home.
export function addLanguage() {
  if (overview.value?.store === 'theme') window.location.assign('/app/translation-settings')
  else openSettings('languages')
}
