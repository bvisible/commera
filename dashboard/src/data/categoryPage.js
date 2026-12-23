//// Neoffice — added file (no upstream equivalent): what the window « Image and text » of a category sends and shows
// (commera.api.admin.category_page).

const FIELDS = ['image', 'text', 'html', 'seo_title', 'seo_description']

export const pageForm = (page) => Object.fromEntries(FIELDS.map((field) => [field, page?.[field] ?? '']))

// The text goes once: plain, or as the editor of a formatted one holds it.
export function pageChanges(form, page) {
  const left = page.is_formatted ? 'text' : 'html'
  return Object.fromEntries(FIELDS.filter((field) => field !== left && form[field] !== (page[field] ?? '')).map((field) => [field, form[field]]))
}

export const plainText = (html) =>
  html
    .replace(/<\/(p|div|li|h[1-6])>|<br\s*\/?>/gi, ' ')
    .replace(/<[^>]*>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .trim()

// The words the shopper reads, on one line.
export const shownText = (form, page) => (page.is_formatted ? plainText(form.html) : form.text.replace(/\s+/g, ' ').trim())

// What Google is told, by the shop's own rule (commera.webshop_catalog.category_texts.dress).
export function googleResult(form, page) {
  const store = (page.site?.name ?? '').trim()
  const title = form.seo_title.trim() || page.title
  const named = !store || (form.seo_title.trim() && title.toLowerCase().includes(store.toLowerCase()))
  return {
    title: named ? title : `${title} | ${store}`,
    description: form.seo_description.trim() || shownText(form, page) || page.default_description,
  }
}
