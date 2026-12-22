//// Neoffice — added file (no upstream equivalent).
// frappe-ui tracks its text out and sets it at weight 420, both drawn for Inter. The design system's Karla is set with normal
// spacing and weight 400. Rewritten as the CSS is built, so frappe-ui's own components follow too. Deliberate tracking
// (0.025em and more: eyebrows, column heads) is left alone.
const INTER_TRACKING = /^0?\.0(0\d|1\d?|2)em$/

export default function neoType() {
  return {
    postcssPlugin: 'neo-type',
    Declaration: {
      'letter-spacing': (decl) => {
        if (INTER_TRACKING.test(decl.value)) decl.value = 'normal'
      },
      'font-weight': (decl) => {
        if (decl.value === '420') decl.value = '400'
      },
    },
  }
}
neoType.postcss = true
