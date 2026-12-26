//// Neoffice — added file (no upstream equivalent): the shared chrome (NeoCockpit) and the accent of neoffice_theme, asked
//// for only where that app is installed (the boot says so, commera/www/commera.py). Without it the dashboard requested a
//// sheet and an endpoint that do not exist.
export const ACCENT_SHEET = '/assets/neoffice_theme/css/spa_accent.css'

export function hasNeofficeTheme(scope = window) {
	return Boolean(scope.neoffice_theme)
}

// The rule of the spellings (data/spelling.js), at the address the server gives; none on a site without the theme.
export function loadSpellings(scope = window, doc = document) {
	if (!scope.spellings_script) return
	const script = doc.createElement('script')
	script.src = scope.spellings_script
	doc.head.appendChild(script)
}

// What the page takes of the theme, asked for by app.js.
export function loadNeofficeTheme(scope = window, doc = document) {
	loadNeofficeAccent(scope, doc)
	loadSpellings(scope, doc)
}

export function loadNeofficeAccent(scope = window, doc = document) {
	if (!hasNeofficeTheme(scope)) return
	const link = doc.createElement('link')
	link.rel = 'stylesheet'
	link.href = ACCENT_SHEET
	doc.head.appendChild(link)
}
