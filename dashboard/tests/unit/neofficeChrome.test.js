//// Neoffice — added file (no upstream equivalent): the dashboard asks for neoffice_theme only where it is installed.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import { ACCENT_SHEET, loadNeofficeAccent } from '../../src/utils/neofficeChrome.js'

function page() {
	const links = []
	return { links, createElement: () => ({}), head: { appendChild: (link) => links.push(link) } }
}

test('a site without neoffice_theme asks for no accent sheet', () => {
	const doc = page()
	loadNeofficeAccent({ neoffice_theme: false }, doc)
	assert.deepEqual(doc.links, [])
})

test('a site with neoffice_theme loads its accent sheet', () => {
	const doc = page()
	loadNeofficeAccent({ neoffice_theme: true }, doc)
	assert.deepEqual(doc.links, [{ rel: 'stylesheet', href: ACCENT_SHEET }])
})

test('the shell itself names no sheet of neoffice_theme', () => {
	const shell = readFileSync(new URL('../../index.html', import.meta.url), 'utf8')
	assert.ok(!shell.includes(ACCENT_SHEET))
})
