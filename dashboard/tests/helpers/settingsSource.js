//// Neoffice — added file (no upstream equivalent): the source of the settings list, with our own parts read where they are listed.
import { readFileSync } from 'node:fs'

const read = (path) => readFileSync(new URL(`../../src/ia/${path}`, import.meta.url), 'utf8')
const parts = new Map([...read('neoSettingsTabs.js').matchAll(/export const (\w+) = (\{[\s\S]*?\n\})/g)].map((match) => [match[1], match[2]]))

export const settingsSource = read('settings.js').replace(/^ {2}(\w+),/gm, (line, name) => (parts.has(name) ? `  ${parts.get(name)},` : line))
