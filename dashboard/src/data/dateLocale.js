//// Neoffice — added file (no upstream equivalent)
// dayjs writes "a few seconds ago" until a locale is chosen. frappe-ui formats with `dayjs/esm`, so they are loaded on
// that build; Arabic is `ar-kw`, because `ar` also turns the digits of dates sent to the server into Arabic ones.
import { dayjs } from 'frappe-ui'
import 'dayjs/esm/locale/ar-kw'
import 'dayjs/esm/locale/de'
import 'dayjs/esm/locale/fr'
import 'dayjs/esm/locale/it'
import { language } from './boot'

const LOCALES = { ar: 'ar-kw', de: 'de', fr: 'fr', it: 'it' }

dayjs.locale(LOCALES[language.split('-')[0].toLowerCase()] ?? 'en')
