//// Neoffice — added file (no upstream equivalent)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { googleResult, pageChanges, pageForm, shownText } from '../../src/data/categoryPage.js'

const PAGE = {
  title: 'Table',
  image: '/files/table.jpg',
  text: 'Carafes.\n\nGlasses.',
  html: '<p>Carafes.</p><p>Glasses.</p>',
  is_formatted: false,
  seo_title: '',
  seo_description: '',
  default_description: 'Discover Table at Example.',
  site: { name: 'Example', address: 'https://example.ch' },
}

test('nothing is sent while nothing changed', () => {
  assert.deepEqual(pageChanges(pageForm(PAGE), PAGE), {})
})

test('a picture taken away and a text emptied are sent empty', () => {
  assert.deepEqual(pageChanges({ ...pageForm(PAGE), image: '', text: '' }, PAGE), { image: '', text: '' })
})

test('a formatted text is sent as the editor holds it, never as plain text', () => {
  const page = { ...PAGE, is_formatted: true }
  assert.deepEqual(pageChanges({ ...pageForm(page), html: '<h2>Hi</h2>', text: 'x' }, page), { html: '<h2>Hi</h2>' })
})

test('Google shows the page as it is until the merchant writes', () => {
  const form = pageForm(PAGE)
  assert.deepEqual(googleResult(form, PAGE), { title: 'Table | Example', description: 'Carafes. Glasses.' })
  assert.equal(googleResult({ ...form, text: '' }, PAGE).description, 'Discover Table at Example.')
})

test('the name of the shop is added once', () => {
  const form = pageForm(PAGE)
  assert.equal(googleResult({ ...form, seo_title: 'Carafes' }, PAGE).title, 'Carafes | Example')
  assert.equal(googleResult({ ...form, seo_title: 'Carafes at EXAMPLE' }, PAGE).title, 'Carafes at EXAMPLE')
})

test('the words of a formatted text are read without its tags', () => {
  const page = { ...PAGE, is_formatted: true }
  assert.equal(shownText({ ...pageForm(page), html: '<h2>Rain &amp; sun</h2><p>All<br>year</p>' }, page), 'Rain & sun All year')
})
