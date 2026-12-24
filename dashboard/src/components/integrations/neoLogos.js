//// Neoffice — added file (no upstream equivalent)
// the methods of the shop with no brand plate of their own. The theme's Streamline drawings are named,
// never copied: this repository is public and their licence does not let it carry them. TWINT ships with payments.
const picture = (href) => ({
  background: '#FFFFFF',
  svg: `<image href="${href}" x="44" y="8" width="24" height="24" />`,
})
const themeDrawing = (alias) => picture(`/assets/neoffice_theme/icons/streamline/${alias}.svg`)

// Drawn with the plates of logos.js.
export const neoLogos = ({ wordmark, lockupGlyph, lockupWordmark }) => ({
  paypal: {
    background: '#FFFFFF',
    svg: wordmark('PayPal', '#003087', 16),
  },
  payrexx: themeDrawing('credit-card'),
  wallee: themeDrawing('credit-card'),
  twint: picture('/assets/payments/images/twint/twint-app-icon.png'),
  transfer_before_shipping: themeDrawing('bank'),
  on_account: themeDrawing('invoice'),
  pay_at_pickup: themeDrawing('coins'), // Neoffice
  // Google Merchant Center: its bag in Google's blue, and the word that tells it from Analytics
  google_merchant: {
    background: '#FFFFFF',
    svg: `${lockupGlyph('<path fill="#4285f4" d="M4 8h16l1.4 12.2A1.6 1.6 0 0 1 19.8 22H4.2a1.6 1.6 0 0 1-1.6-1.8z"/><path fill="none" stroke="#1967d2" stroke-width="2" stroke-linecap="round" d="M8 10.5V6a4 4 0 0 1 8 0v4.5"/>', 24, 24, 20, 14)}${lockupWordmark('Merchant', '#3C4043', 40, 13)}`,
  },
})
