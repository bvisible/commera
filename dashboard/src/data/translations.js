import { ref } from 'vue'
import { createAdminCaller } from './adminCaller'
//// Neoffice — used by addLanguage: the theme has its own screen for the languages
import { openSettings } from '../ia/settingsRoute'

const { attempt, call } = createAdminCaller('translations.')

// The overview's answer feeds the overview page and the editor's language menu alike.
const overview = ref(null)
const overviewError = ref(null)

async function loadOverview() {
  const { data, error } = await attempt('get_overview')
  overviewError.value = error
  if (data) overview.value = data
  return data
}

// //// Neoffice — the theme's languages are set on its Translation Settings form: one added in Commera would serve no
// //// page, and the Settings space (/app/setup) is the administrator's, so it sends a merchant home
export function addLanguage() {
  if (overview.value?.store === 'theme') window.location.assign('/app/translation-settings')
  else openSettings('languages')
}

export function useTranslationOverview() {
  return { overview, overviewError, loadOverview }
}

export function getItems(params) {
  return attempt('get_items', params)
}

export function searchTranslations(language, text) {
  return call('search_translations', { language, text })
}

// Resolves to the number saved, or null when the server refused the batch.
export function saveTranslations(language, translations) {
  return call('save_translations', { language, translations })
}
