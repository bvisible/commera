//// Neoffice — added file (no upstream equivalent)
import { markRaw } from 'vue'
import NoraIcon from '../components/NoraIcon.vue'
import { canUseNora } from '../data/boot'
import { NORA_NAME, openNora } from '../data/nora'

// Flow exists on Frappe 16 only: Nora opens her Quick Chat in its place. One assistant entry, never two: Nora where she is
// available, else Flow where upstream's flag says so.
// `nora: true` keeps the chrome's orb button from getting a second row (ia/cockpitNav.js).
const nora = {
  label: NORA_NAME,
  icon: markRaw(NoraIcon),
  shortcut: 'Mod+I',
  nora: true,
  onClick: () => openNora(),
}

export const pickAssistant = (flow) => (canUseNora ? [nora] : flow)
